"""Unit tests for dual-engine BrowserSessionManager (Chrome + Firefox)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cloak_manager.launcher import BrowserSessionManager, EngineManager
from cloak_manager.storage import ProfileStore


class _FakePage:
    def __init__(self, url: str = "about:blank") -> None:
        self.url = url
        self.closed = False
        self.brought_to_front = False

    def goto(self, url: str, **_kwargs) -> None:
        self.url = url

    def close(self) -> None:
        self.closed = True

    def is_closed(self) -> bool:
        return self.closed

    def bring_to_front(self) -> None:
        self.brought_to_front = True


class _FakeRequest:
    def __init__(self, url: str, method: str = "GET") -> None:
        self.url = url
        self.method = method


class _FakeRoute:
    def __init__(self, url: str) -> None:
        self.request = _FakeRequest(url)
        self.aborted_reason: str | None = None
        self.continued = False

    def abort(self, reason: str = "failed") -> None:
        self.aborted_reason = reason

    def continue_(self) -> None:
        self.continued = True


class _FakeContext:
    def __init__(self) -> None:
        self.pages = [_FakePage()]
        self.added_cookies = []
        self.listeners: dict[str, list] = {}
        self.init_scripts: list[str] = []
        self.routes: list[tuple] = []
        self.closed = False

    def new_page(self) -> _FakePage:
        p = _FakePage()
        self.pages.append(p)
        return p

    def add_init_script(self, script: str) -> None:
        self.init_scripts.append(script)

    def route(self, pattern, handler) -> None:
        self.routes.append((pattern, handler))

    def add_cookies(self, cookies: list[dict]) -> None:
        self.added_cookies.extend(cookies)

    def cookies(self) -> list[dict]:
        return list(self.added_cookies)

    def on(self, event: str, cb) -> None:
        self.listeners.setdefault(event, []).append(cb)

    def _sync(self, coro) -> None:
        coro.close()

    def trigger_popup(self) -> _FakePage:
        p = _FakePage("https://popup.example")
        self.pages.append(p)
        for cb in self.listeners.get("page", []):
            cb(p)
        return p

    def close(self) -> None:
        self.closed = True
        for cb in self.listeners.get("close", []):
            cb()


class _FakeChromium:
    def __init__(self, contexts: list[_FakeContext], launch_calls: list[dict]) -> None:
        self._contexts = contexts
        self._launch_calls = launch_calls

    def launch_persistent_context(self, **kwargs) -> _FakeContext:
        self._launch_calls.append(kwargs)
        ctx = _FakeContext()
        self._contexts.append(ctx)
        return ctx


class _FakePwMgr:
    def __init__(self, contexts: list[_FakeContext], launch_calls: list[dict]) -> None:
        self.chromium = _FakeChromium(contexts, launch_calls)

    def start(self):
        return self

    def stop(self):
        pass


class TestLauncher(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ProfileStore(Path(self.tmp.name) / "data")
        self.engine = EngineManager()
        self.manager = BrowserSessionManager(self.store, self.engine)
        self.chrome_contexts: list[_FakeContext] = []
        self.ff_contexts: list[_FakeContext] = []
        self.chrome_calls: list[dict] = []

    def tearDown(self) -> None:
        self.manager.stop_all()
        self.tmp.cleanup()

    def test_launch_chrome_and_firefox_concurrently(self) -> None:
        p_chrome = self.store.create_profile(
            {
                "name": "Chrome Acc",
                "start_url": "https://example.com",
                "quick": {"tab_mode": "single_locked"},
                "connection": {"block_port_scan": "3389;5900"},
                "software": {"browser": "chrome", "browser_brand": "Chrome"},
                "hardware": {
                    "bluetooth_enabled": False,
                    "device_memory": 156,
                    "hardware_concurrency": 64,
                    "webgl_metadata_mode": "masked",
                    "webgl_vendor": "Google Inc. (NVIDIA)",
                    "webgl_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Laptop GPU (0x000028E0) Direct3D11 vs_5_0 ps_5_0, D3D11)",
                    "allow_js_gpu_fallback": False,
                },
            }
        )
        self.assertEqual(self.store.profile_dir(p_chrome["id"]), self.store.data_dir / p_chrome["id"])
        p_firefox = self.store.create_profile(
            {
                "name": "Firefox Acc",
                "start_url": "https://example.org",
                "software": {"browser": "firefox"},
            }
        )

        imp = self.manager.import_cookies(
            p_chrome["id"], '[{"name":"sid","value":"xyz","domain":".example.com","path":"/"}]'
        )
        self.assertEqual(imp["mode"], "pending")

        def _fake_new_browser(_pw, **_kw):
            ctx = _FakeContext()
            self.ff_contexts.append(ctx)
            return ctx

        fake_pw = _FakePwMgr(self.chrome_contexts, self.chrome_calls)

        with (
            patch("camoufox.sync_api.NewBrowser", side_effect=_fake_new_browser),
            patch("playwright.sync_api.sync_playwright", return_value=fake_pw),
        ):
            sess1 = self.manager.launch_profile(p_chrome["id"], remote_port=9235)
            self.assertEqual(sess1["status"], "running")
            self.assertEqual(sess1["remote_port"], 9235)
            self.assertEqual(sess1["debug_url"], "http://127.0.0.1:9235")
            self.assertEqual(sess1["current_url"], "https://example.com")
            self.assertEqual(len(self.chrome_calls), 1)
            self.assertIn("--remote-debugging-port=9235", self.chrome_calls[0]["args"])
            self.assertIn("--fingerprint-hardware-concurrency=64", self.chrome_calls[0]["args"])
            self.assertIn("--fingerprinting-client-rects-noise", self.chrome_calls[0]["args"])
            self.assertIn("--ignore-gpu-blocklist", self.chrome_calls[0]["args"])
            self.assertIn("--disable-blink-features=WebBluetooth", self.chrome_calls[0]["args"])
            self.assertEqual(
                self.chrome_calls[0]["env"]["COMPUTERNAME"],
                p_chrome["software"]["device_name"],
            )
            # Pure C++ Chrome mode (default allow_js_gpu_fallback=False) injects ZERO JS init scripts
            self.assertEqual(self.chrome_contexts[0].init_scripts, [])
            self.assertEqual(len(self.chrome_contexts[0].added_cookies), 1)
            self.assertEqual(self.store.load_pending_cookies(p_chrome["id"]), [])
            self.assertFalse(self.store.fingerprint_path(p_chrome["id"]).exists())

            from cloak_manager.launcher import _build_optional_init_script

            # Default Chrome profile emits ZERO JS; opt-in allow_js_gpu_fallback enables extra JS hooks
            self.assertEqual(_build_optional_init_script(p_chrome, "chrome"), "")
            p_media = self.store.create_profile(
                {
                    "name": "Chrome Opt-In JS Fallback",
                    "hardware": {
                        "mac_address": "86:15:68:2F:EE:26",
                        "hide_media_devices": False,
                        "allow_js_gpu_fallback": True,
                    },
                    "software": {"browser": "chrome", "device_name": "DESKTOP-MEDIA99"},
                }
            )
            media_js = _build_optional_init_script(p_media, "chrome")
            self.assertIn("readPixels", media_js)
            self.assertIn("getChannelData", media_js)
            self.assertIn("enumerateDevices", media_js)
            self.assertIn("DESKTOP-MEDIA99", media_js)
            self.assertIn("2FEE26", media_js)

            ff_js = _build_optional_init_script(p_firefox, "firefox")
            self.assertIn("wrappedJSObject", ff_js)
            self.assertIn("getBoundingClientRect", ff_js)
            self.assertIn("getChannelData", ff_js)

            # Port-scan blocker route registered on Chrome context
            self.assertGreaterEqual(len(self.chrome_contexts[0].routes), 1)
            _, handler = self.chrome_contexts[0].routes[0]
            blocked_route = _FakeRoute("http://127.0.0.1:3389/probe")
            handler(blocked_route)
            self.assertEqual(blocked_route.aborted_reason, "blockedbyclient")

            allowed_route = _FakeRoute("http://127.0.0.1:8080/ok")
            handler(allowed_route)
            self.assertTrue(allowed_route.continued)

            # Single-tab lock closes newly spawned tabs
            popup = self.chrome_contexts[0].trigger_popup()
            self.assertTrue(popup.closed)

            # Live export & import while running
            exported = self.manager.export_cookies(p_chrome["id"])
            self.assertEqual(exported["source"], "live")
            self.assertEqual(len(exported["cookies"]), 1)

            live_imp = self.manager.import_cookies(
                p_chrome["id"], '[{"name":"k2","value":"v2","domain":".example.com","path":"/"}]'
            )
            self.assertEqual(live_imp["mode"], "live")
            self.assertEqual(len(self.manager.export_cookies(p_chrome["id"])["cookies"]), 2)

            # Open Firefox profile concurrently alongside Chrome profile
            sess2 = self.manager.launch_profile(p_firefox["id"], replace_active=False)
            self.assertEqual(sess2["status"], "running")
            self.assertTrue(self.store.fingerprint_path(p_firefox["id"]).exists())
            self.assertTrue(self.manager.is_running(p_chrome["id"]))
            self.assertTrue(self.manager.is_running(p_firefox["id"]))

            self.manager.stop_all()
            self.assertFalse(self.manager.is_running(p_chrome["id"]))
            self.assertFalse(self.manager.is_running(p_firefox["id"]))


if __name__ == "__main__":
    unittest.main()
