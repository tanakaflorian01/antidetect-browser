"""Unit tests for Chromium search engine detection, setup, and native pre-setup fallback."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from cloak_manager.launcher import (
    ProfileSession,
    _QUERY_SEARCH_ENGINES_JS,
    _build_native_prereq_args,
    _ensure_chrome_search_engine,
    _is_chrome_search_engine_configured,
    _sanitize_offscreen_window_placement,
)
from cloak_manager.storage import ProfileStore


class _FakeLocator:
    def __init__(self, page: "_FakeSettingsPage", selector: str, *, text_filter: str | None = None, index: int | None = None) -> None:
        self._page = page
        self._selector = selector
        self._text_filter = text_filter
        self._index = index

    @property
    def first(self) -> "_FakeLocator":
        return _FakeLocator(self._page, self._selector, text_filter=self._text_filter, index=0)

    @property
    def last(self) -> "_FakeLocator":
        return _FakeLocator(self._page, self._selector, text_filter=self._text_filter, index=-1)

    def nth(self, idx: int) -> "_FakeLocator":
        return _FakeLocator(self._page, self._selector, text_filter=self._text_filter, index=idx)

    def filter(self, *, has_text: str | None = None) -> "_FakeLocator":
        return _FakeLocator(self._page, self._selector, text_filter=has_text, index=self._index)

    def locator(self, sub_selector: str) -> "_FakeLocator":
        combined = f"{self._selector} >> {sub_selector}"
        return _FakeLocator(self._page, combined, text_filter=self._text_filter, index=None)

    def count(self) -> int:
        if "expandList" in self._selector:
            return 1 if self._page.list_collapsed else 0
        if "search-engine-entry" in self._selector:
            kw = (self._text_filter or "").lower()
            hits = [
                e for e in self._page.all_engines()
                if not kw or kw in e["keyword"].lower() or kw in e["name"].lower()
            ]
            return len(hits)
        return 1

    def is_visible(self) -> bool:
        if "search-engine-entry" in self._selector:
            kw = (self._text_filter or "").lower()
            for idx, e in enumerate(self._page.all_engines()):
                if not kw or kw in e["keyword"].lower() or kw in e["name"].lower():
                    if self._page.list_collapsed and e.get("_group") == "actives" and idx >= 6:
                        return False
                    return True
            return False
        return True

    def is_enabled(self) -> bool:
        if "actionButton" in self._selector:
            self._page.action_enabled_polls += 1
            return self._page.action_enabled_polls >= 2
        return True

    def fill(self, value: str, timeout: int = 0) -> None:
        del timeout
        self._page.events.append(("fill", self._selector, value))
        if "searchEngine" in self._selector:
            self._page.dialog_values["name"] = value
        elif "keyword" in self._selector:
            self._page.dialog_values["keyword"] = value
        elif "queryUrl" in self._selector:
            self._page.dialog_values["url"] = value
        elif self._index == 0:
            self._page.dialog_values["name"] = value
        elif self._index == 1:
            self._page.dialog_values["keyword"] = value
        elif self._index == 2:
            self._page.dialog_values["url"] = value

    def click(self, timeout: int = 0) -> None:
        del timeout
        self._page.events.append(("click", self._selector, self._text_filter))
        if "addSearchEngine" in self._selector:
            self._page.dialog_open = True
            return
        if "actionButton" in self._selector:
            self._page.actives.append(
                {
                    "name": self._page.dialog_values["name"],
                    "keyword": self._page.dialog_values["keyword"],
                    "url": self._page.dialog_values["url"],
                    "default": False,
                    "_group": "actives",
                }
            )
            self._page.dialog_open = False
            return
        if "expandList" in self._selector:
            self._page.list_collapsed = False
            return
        if "moreActions" in self._selector:
            self._page.menu_target = self._text_filter
            return
        if "makeDefault" in self._selector:
            target = (self._page.menu_target or "").lower()
            for e in self._page.all_engines():
                is_match = e["keyword"].lower() == target or e["name"].lower() == target
                e["default"] = is_match
            return
        raise AssertionError(f"Unexpected click on selector: {self._selector}")


class _FakeSettingsPage:
    def __init__(
        self,
        *,
        defaults: list[dict[str, Any]] | None = None,
        actives: list[dict[str, Any]] | None = None,
        others: list[dict[str, Any]] | None = None,
        list_collapsed: bool = False,
    ) -> None:
        self.url = "about:blank"
        self.defaults = list(defaults or [])
        self.actives = list(actives or [])
        self.others = list(others or [])
        self.list_collapsed = list_collapsed
        self.dialog_open = False
        self.dialog_values: dict[str, str] = {}
        self.menu_target: str | None = None
        self.action_enabled_polls = 0
        self.events: list[tuple[Any, ...]] = []
        self.waits: list[int] = []
        self.evaluated_scripts: list[str] = []

    def all_engines(self) -> list[dict[str, Any]]:
        return [*self.defaults, *self.actives, *self.others]

    def goto(self, url: str, **_kwargs) -> None:
        self.url = url
        self.events.append(("goto", url))

    def wait_for_timeout(self, ms: int) -> None:
        self.waits.append(ms)

    def evaluate(self, script: str, arg: Any = None) -> dict[str, Any]:
        self.evaluated_scripts.append(script)
        kw = str(arg or "").lower()
        engines = self.all_engines()
        hit = next((e for e in engines if e["keyword"].lower() == kw), None)
        return {
            "total": len(engines),
            "exists": hit is not None,
            "isDefault": bool(hit and (hit.get("default") or hit.get("isDefault"))),
        }

    def locator(self, selector: str) -> _FakeLocator:
        return _FakeLocator(self, selector)

    def get_by_role(self, role: str, name: str = "") -> _FakeLocator:
        raise AssertionError(f"Should not rely on English get_by_role({role!r}, {name!r})")


class _FakePreSetupContext:
    def __init__(self, on_close=None) -> None:
        self.pages = [_FakeSettingsPage()]
        self.added_cookies: list[dict[str, Any]] = []
        self._on_close = on_close

    def new_page(self) -> _FakeSettingsPage:
        pg = _FakeSettingsPage()
        self.pages.append(pg)
        return pg

    def add_cookies(self, cookies: list[dict[str, Any]]) -> None:
        self.added_cookies.extend(cookies)

    def close(self) -> None:
        if self._on_close is not None:
            self._on_close()


class _FakePreSetupPw:
    def __init__(self, calls: list[dict[str, Any]], on_close_by_pass) -> None:
        self._calls = calls
        self._on_close_by_pass = on_close_by_pass
        self.chromium = self

    def start(self) -> "_FakePreSetupPw":
        return self

    def stop(self) -> None:
        pass

    def launch_persistent_context(self, **kwargs) -> _FakePreSetupContext:
        pass_idx = len(self._calls)
        self._calls.append(kwargs)
        cb = self._on_close_by_pass[pass_idx] if pass_idx < len(self._on_close_by_pass) else None
        return _FakePreSetupContext(on_close=cb)


class TestChromeSearchEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_prefs(self, user_data_dir: Path, data: dict[str, Any], filename: str = "Preferences") -> Path:
        p = user_data_dir / "Default" / filename
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data), encoding="utf-8")
        return p

    def test_is_configured_checks_missing_nosearch_and_valid_sources(self) -> None:
        udir = self.root / "p1"
        self.assertFalse(_is_chrome_search_engine_configured(udir, "google.com"))

        # Unconfigured state matching Profile 8592
        self._write_prefs(udir, {"intl": {"selected_languages": "en-US,en"}})
        self.assertFalse(_is_chrome_search_engine_configured(udir, "google.com"))

        # 'No Search' must never be treated as configured
        self._write_prefs(
            udir,
            {
                "default_search_provider": {"guid": "485bf7d3-0215-45af-87dc-538868000001"},
                "default_search_provider_data": {
                    "mirrored_template_url_data": {
                        "keyword": "google.com",
                        "url": "http://{searchTerms}",
                    }
                },
            },
        )
        self.assertFalse(_is_chrome_search_engine_configured(udir, "google.com"))

        # Valid mirrored_template_url_data in Preferences
        self._write_prefs(
            udir,
            {
                "default_search_provider": {"guid": "guid-google-1"},
                "default_search_provider_data": {
                    "mirrored_template_url_data": {
                        "keyword": "google.com",
                        "url": "https://www.google.com/search?q={searchTerms}",
                    }
                },
            },
        )
        self.assertTrue(_is_chrome_search_engine_configured(udir, "google.com"))

        # Valid template_url_data in Secure Preferences fallback
        udir2 = self.root / "p2"
        self._write_prefs(udir2, {"default_search_provider": {"guid": "guid-google-2"}})
        self._write_prefs(
            udir2,
            {
                "default_search_provider_data": {
                    "template_url_data": {
                        "keyword": "google.com",
                        "url": "https://www.google.com/search?q=%s",
                        "sync_guid": "guid-google-2",
                    }
                }
            },
            filename="Secure Preferences",
        )
        self.assertTrue(_is_chrome_search_engine_configured(udir2, "google.com"))

    def test_build_native_prereq_args_headless_and_offscreen(self) -> None:
        headless_args = _build_native_prereq_args(r"d:\tmp\profile", headless_mode=True)
        self.assertIn("--headless=new", headless_args)
        self.assertIn("--lang=en-US", headless_args)
        self.assertIn("--window-size=1280,900", headless_args)
        self.assertIn("--remote-debugging-pipe", headless_args)
        self.assertNotIn("--start-maximized", headless_args)
        self.assertFalse(any(a.startswith("--proxy-server") for a in headless_args))

        offscreen_args = _build_native_prereq_args(r"d:\tmp\profile", headless_mode=False)
        self.assertIn("--window-position=-32000,-32000", offscreen_args)
        self.assertNotIn("--headless=new", offscreen_args)

    def test_sanitize_offscreen_window_placement(self) -> None:
        udir = self.root / "wp"
        prefs_path = self._write_prefs(
            udir,
            {
                "default_search_provider": {"guid": "guid-123"},
                "browser": {"window_placement": {"left": -32000, "top": -32000, "right": -30720, "bottom": -31100}},
            },
        )
        _sanitize_offscreen_window_placement(udir)
        after = json.loads(prefs_path.read_text(encoding="utf-8"))
        self.assertNotIn("window_placement", after["browser"])
        self.assertEqual(after["default_search_provider"]["guid"], "guid-123")

        normal_udir = self.root / "wp_normal"
        normal_path = self._write_prefs(
            normal_udir,
            {"browser": {"window_placement": {"left": 10, "top": 10, "right": 1200, "bottom": 800}}},
        )
        _sanitize_offscreen_window_placement(normal_udir)
        after_normal = json.loads(normal_path.read_text(encoding="utf-8"))
        self.assertEqual(after_normal["browser"]["window_placement"]["left"], 10)

    def test_ensure_chrome_search_engine_adds_expands_and_sets_default(self) -> None:
        udir = self.root / "add_google"
        self._write_prefs(udir, {})
        starter_actives = [
            {"name": n, "keyword": k, "url": f"https://example/{k}", "default": False, "_group": "actives"}
            for n, k in [
                ("Bookmarks", "@bookmarks"),
                ("History", "@history"),
                ("Tabs", "@tabs"),
                ("Gemini", "@gemini"),
                ("Page", "@page"),
                ("Google AI Mode", "@aimode"),
            ]
        ]
        page = _FakeSettingsPage(
            defaults=[{"name": "No Search", "keyword": "nosearch", "url": "http://{searchTerms}", "default": True, "_group": "defaults"}],
            actives=starter_actives,
            list_collapsed=True,
        )
        ok = _ensure_chrome_search_engine(page, udir, "google")
        self.assertTrue(ok)
        self.assertIn("list.actives", _QUERY_SEARCH_ENGINES_JS)
        self.assertEqual(page.url, "chrome://settings/searchEngines")
        self.assertFalse(page.list_collapsed)
        self.assertGreaterEqual(page.action_enabled_polls, 2)
        google = next(e for e in page.actives if e["keyword"] == "google.com")
        self.assertTrue(google["default"])
        self.assertIn(("click", "cr-button#addSearchEngine, button#addSearchEngine", None), page.events)
        self.assertIn(("fill", "settings-search-engine-edit-dialog, search-engine-edit-dialog >> cr-input#searchEngine input, #searchEngine input", "Google"), page.events)
        self.assertIn(("fill", "settings-search-engine-edit-dialog, search-engine-edit-dialog >> cr-input#keyword input, #keyword input", "google.com"), page.events)
        self.assertIn(("fill", "settings-search-engine-edit-dialog, search-engine-edit-dialog >> cr-input#queryUrl input, #queryUrl input", "https://www.google.com/search?q=%s"), page.events)
        self.assertTrue(any(ev[0] == "click" and "expandList" in ev[1] for ev in page.events))
        self.assertTrue(any(ev[0] == "click" and "makeDefault" in ev[1] for ev in page.events))

    def test_ensure_chrome_search_engine_skips_add_when_existing_in_actives(self) -> None:
        udir = self.root / "bing_exists"
        self._write_prefs(udir, {})
        page = _FakeSettingsPage(
            defaults=[{"name": "No Search", "keyword": "nosearch", "url": "http://{searchTerms}", "default": True, "_group": "defaults"}],
            actives=[{"name": "Microsoft Bing", "keyword": "bing.com", "url": "https://www.bing.com/search?q=%s", "default": False, "_group": "actives"}],
        )
        ok = _ensure_chrome_search_engine(page, udir, "bing")
        self.assertTrue(ok)
        self.assertFalse(any(ev[0] == "click" and "addSearchEngine" in ev[1] for ev in page.events))
        self.assertTrue(page.actives[0]["default"])

    def test_prepare_native_chrome_prereqs_fallbacks_and_skips(self) -> None:
        store = ProfileStore(self.root / "data")
        profile = store.create_profile({"name": "P", "software": {"browser": "chrome", "search_engine": "google"}})
        bdir = store.browser_data_dir(profile["id"])
        bdir.mkdir(parents=True, exist_ok=True)
        sess = ProfileSession(profile, store, lambda *_a: None)

        # Case 1: Pass 1 fails to persist -> Pass 2 runs offscreen, persists Google, and sanitizes window_placement
        calls: list[dict[str, Any]] = []

        def _persist_on_pass2() -> None:
            self._write_prefs(
                bdir,
                {
                    "browser": {"window_placement": {"left": -32000, "top": -32000}},
                    "default_search_provider": {"guid": "g-pass2"},
                    "default_search_provider_data": {
                        "mirrored_template_url_data": {
                            "keyword": "google.com",
                            "url": "https://www.google.com/search?q={searchTerms}",
                        }
                    },
                },
            )

        fake_pw = _FakePreSetupPw(calls, [None, _persist_on_pass2])
        with (
            patch("playwright.sync_api.sync_playwright", return_value=fake_pw),
            patch("cloak_manager.launcher._ensure_chrome_search_engine", return_value=False),
            patch("cloak_manager.launcher.time.sleep"),
        ):
            sess._prepare_native_chrome_prereqs(
                "chrome.exe", str(bdir), ["--proxy-server=http://1.2.3.4:8080"], None, "google"
            )
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0]["headless"])
        self.assertFalse(calls[1]["headless"])
        self.assertIn("--window-position=-32000,-32000", calls[1]["args"])
        self.assertFalse(any(a.startswith("--proxy-server") for a in calls[0]["args"]))
        saved = json.loads((bdir / "Default" / "Preferences").read_text(encoding="utf-8"))
        self.assertNotIn("window_placement", saved["browser"])
        self.assertTrue(_is_chrome_search_engine_configured(bdir, "google.com"))

        # Case 2: Already configured and no pending cookies -> 0 launches
        calls_skip: list[dict[str, Any]] = []
        with patch("playwright.sync_api.sync_playwright", return_value=_FakePreSetupPw(calls_skip, [])):
            sess._prepare_native_chrome_prereqs("chrome.exe", str(bdir), [], None, "google")
        self.assertEqual(len(calls_skip), 0)

        # Case 3: Pass 1 persists -> only 1 launch (no Pass 2)
        profile2 = store.create_profile({"name": "P2", "software": {"browser": "chrome", "search_engine": "google"}})
        bdir2 = store.browser_data_dir(profile2["id"])
        bdir2.mkdir(parents=True, exist_ok=True)
        sess2 = ProfileSession(profile2, store, lambda *_a: None)
        calls_once: list[dict[str, Any]] = []

        def _persist_on_pass1() -> None:
            self._write_prefs(
                bdir2,
                {
                    "default_search_provider": {"guid": "g-pass1"},
                    "default_search_provider_data": {
                        "mirrored_template_url_data": {
                            "keyword": "google.com",
                            "url": "https://www.google.com/search?q={searchTerms}",
                        }
                    },
                },
            )

        with (
            patch("playwright.sync_api.sync_playwright", return_value=_FakePreSetupPw(calls_once, [_persist_on_pass1])),
            patch("cloak_manager.launcher._ensure_chrome_search_engine", return_value=True),
            patch("cloak_manager.launcher.time.sleep"),
        ):
            sess2._prepare_native_chrome_prereqs("chrome.exe", str(bdir2), [], None, "google")
        self.assertEqual(len(calls_once), 1)
        self.assertTrue(calls_once[0]["headless"])


if __name__ == "__main__":
    unittest.main()
