"""Unit and integration tests for anti-bot diagnostics, TLS parsing, tab opening, and REST endpoints."""

from __future__ import annotations

import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from cloak_manager.diagnostics import (
    DIAGNOSTIC_TEST_SITES,
    evaluate_diagnostics_report,
    evaluate_native_chrome_diagnostics,
    parse_tls_probe_response,
    resolve_test_site_urls,
)
from cloak_manager.launcher import BrowserSessionManager, EngineManager
from cloak_manager.models import default_profile
from cloak_manager.server import LocalManagerServer
from cloak_manager.storage import ProfileStore


class _FakeDiagPage:
    def __init__(self, url: str = "about:blank", telemetry: dict | None = None, tls_json: str = "") -> None:
        self.url = url
        self.closed = False
        self.brought_to_front = False
        self.visited: list[str] = []
        self._telemetry = telemetry or {}
        self._tls_json = tls_json

    def goto(self, url: str, **_kwargs) -> None:
        self.url = url
        self.visited.append(url)

    def evaluate(self, script: str):
        if "document.body" in script:
            return self._tls_json
        return dict(self._telemetry)

    def close(self) -> None:
        self.closed = True

    def is_closed(self) -> bool:
        return self.closed

    def bring_to_front(self) -> None:
        self.brought_to_front = True


class _FakeDiagContext:
    def __init__(self, telemetry: dict, tls_json: str) -> None:
        self.primary = _FakeDiagPage("about:blank", telemetry, tls_json)
        self.pages = [self.primary]
        self.created_pages: list[_FakeDiagPage] = []
        self.listeners: dict[str, list] = {}
        self.closed = False
        self._telemetry = telemetry
        self._tls_json = tls_json

    def new_page(self) -> _FakeDiagPage:
        p = _FakeDiagPage("about:blank", self._telemetry, self._tls_json)
        self.pages.append(p)
        self.created_pages.append(p)
        for cb in self.listeners.get("page", []):
            cb(p)
        return p

    def add_init_script(self, _script: str) -> None:
        pass

    def route(self, _pattern, _handler) -> None:
        pass

    def add_cookies(self, _cookies) -> None:
        pass

    def cookies(self) -> list[dict]:
        return []

    def on(self, event: str, cb) -> None:
        self.listeners.setdefault(event, []).append(cb)

    def _sync(self, coro) -> None:
        coro.close()

    def close(self) -> None:
        self.closed = True
        for cb in self.listeners.get("close", []):
            cb()


class _FakeChromium:
    def __init__(self, ctx: _FakeDiagContext) -> None:
        self._ctx = ctx

    def launch_persistent_context(self, **_kwargs) -> _FakeDiagContext:
        return self._ctx


class _FakePw:
    def __init__(self, ctx: _FakeDiagContext) -> None:
        self.chromium = _FakeChromium(ctx)

    def start(self):
        return self

    def stop(self) -> None:
        pass


class TestDiagnosticsUnit(unittest.TestCase):
    def test_clean_chrome_telemetry_scores_100(self) -> None:
        profile = default_profile("Clean Chrome", seed=12345)
        telemetry = {
            "webdriver": False,
            "pluginsLength": 5,
            "windowChromeType": "object",
            "userAgent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/148.0.0.0 Safari/537.36",
            "hardwareConcurrency": 6,
            "deviceMemory": 8,
            "screenWidth": 1600,
            "screenHeight": 900,
            "devicePixelRatio": 1,
            "timezone": "Asia/Ho_Chi_Minh",
            "language": "vi-VN",
            "webglVendor": "Google Inc. (NVIDIA)",
            "webglRenderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Laptop GPU (0x000028E0) Direct3D11 vs_5_0 ps_5_0, D3D11)",
            "webglBlocked": False,
            "canvasToDataUrlNative": True,
            "webglGetParamNative": True,
            "deviceMemoryNative": True,
        }
        tls = {
            "ok": True,
            "source": "https://tls.browserleaks.com/json",
            "ip": "203.0.113.5",
            "tls_version": "TLSv1.3",
            "ja3_hash": "aaa",
            "ja3n_hash": "bbb",
            "ja4": "t13d1516h2_8daaf6152771_e5627efa2ab1",
            "akamai": "ccc",
        }
        report = evaluate_diagnostics_report(profile, telemetry, tls_info=tls, chrome_version="148.0.7778.215")
        self.assertEqual(report["overall_score"], 100)
        self.assertEqual(report["overall_status"], "pass")
        self.assertEqual(report["summary"]["fail"], 0)
        self.assertEqual(report["summary"]["warn"], 0)

    def test_leaky_playwright_telemetry_fails_expected_checks(self) -> None:
        profile = default_profile("Leaky Chrome", seed=12345)
        telemetry = {
            "webdriver": True,
            "pluginsLength": 0,
            "windowChromeType": "undefined",
            "userAgent": "Mozilla/5.0 HeadlessChrome/148.0.0.0 Safari/537.36",
            "hardwareConcurrency": 7,
            "deviceMemory": 32,
            "webglVendor": "Google Inc. (Google)",
            "webglRenderer": "ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero)))",
            "webglBlocked": False,
            "canvasToDataUrlNative": False,
            "webglGetParamNative": True,
            "deviceMemoryNative": True,
        }
        report = evaluate_diagnostics_report(profile, telemetry, chrome_version="148.0.7778.215")
        self.assertEqual(report["overall_status"], "fail")
        self.assertLess(report["overall_score"], 40)
        status_by_id = {c["id"]: c["status"] for c in report["checks"]}
        self.assertEqual(status_by_id["navigator_webdriver"], "fail")
        self.assertEqual(status_by_id["navigator_plugins"], "fail")
        self.assertEqual(status_by_id["window_chrome"], "fail")
        self.assertEqual(status_by_id["user_agent_leak"], "fail")
        self.assertEqual(status_by_id["hardware_concurrency"], "fail")
        self.assertEqual(status_by_id["device_memory"], "fail")
        self.assertEqual(status_by_id["webgl_renderer"], "fail")
        self.assertEqual(status_by_id["native_code_integrity"], "warn")

    def test_clean_firefox_telemetry_scores_100(self) -> None:
        profile = default_profile("Clean FF", seed=12345)
        profile["software"]["browser"] = "firefox"
        profile["software"]["os"] = "windows"
        telemetry = {
            "webdriver": False,
            "pluginsLength": 0,
            "windowChromeType": "undefined",
            "userAgent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:158.0) Gecko/20100101 Firefox/158.0",
            "hardwareConcurrency": 6,
            "deviceMemory": None,
            "webglVendor": "Google Inc. (NVIDIA)",
            "webglRenderer": "ANGLE (NVIDIA, NVIDIA GeForce GTX 980 Direct3D11 vs_5_0 ps_5_0), or similar",
            "webglBlocked": False,
            "canvasToDataUrlNative": True,
            "webglGetParamNative": True,
            "deviceMemoryNative": True,
        }
        report = evaluate_diagnostics_report(profile, telemetry)
        self.assertEqual(report["overall_score"], 100)
        self.assertEqual(report["overall_status"], "pass")

    def test_parse_tls_probe_response_formats(self) -> None:
        bl = json.dumps(
            {
                "ip": "1.2.3.4",
                "ja3_hash": "j3",
                "ja3n_hash": "j3n",
                "ja4": "t13d",
                "akamai_hash": "ak",
                "tls_version": "TLSv1.3",
                "user_agent": "Chrome",
            }
        )
        r1 = parse_tls_probe_response(bl, "https://tls.browserleaks.com/json")
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["ja3n_hash"], "j3n")
        self.assertEqual(r1["ja4"], "t13d")
        self.assertEqual(r1["akamai"], "ak")

        peet = json.dumps(
            {
                "ip": "5.6.7.8",
                "user_agent": "Firefox",
                "tls": {
                    "ja3_hash": "pj3",
                    "ja3n_hash": "pj3n",
                    "ja4": "pt13",
                    "tls_version_negotiated": "772",
                },
                "http2": {"akamai_fingerprint_hash": "pak"},
            }
        )
        r2 = parse_tls_probe_response(f"  {peet}  ", "https://tls.peet.ws/api/all")
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["ja4"], "pt13")
        self.assertEqual(r2["akamai"], "pak")

        r_bad = parse_tls_probe_response("not json at all", "https://example.com")
        self.assertFalse(r_bad["ok"])

    def test_resolve_test_site_urls_and_validation(self) -> None:
        self.assertGreaterEqual(len(DIAGNOSTIC_TEST_SITES), 9)
        self.assertEqual(DIAGNOSTIC_TEST_SITES[0]["id"], "browserinsight")
        items = resolve_test_site_urls(
            ["browserscan_bot", "browserscan_bot", "deviceandbrowserinfo"],
            ["iphey.com", "https://pixelscan.net", "https://www.browserscan.net/bot-detection"],
        )
        urls = [it["url"] for it in items]
        self.assertEqual(
            urls,
            [
                "https://www.browserscan.net/bot-detection",
                "https://deviceandbrowserinfo.com/are_you_a_bot",
                "https://iphey.com",
                "https://pixelscan.net",
            ],
        )
        with self.assertRaises(ValueError):
            resolve_test_site_urls([], [])
        with self.assertRaises(ValueError):
            resolve_test_site_urls([], ["javascript:alert(1)"])
        with self.assertRaises(ValueError):
            resolve_test_site_urls(["unknown_site"], [])

    def test_native_chrome_diagnostics_and_geometry_check(self) -> None:
        profile = default_profile("Native Chrome", seed=12345)
        clean_args = [
            "--user-data-dir=./p",
            "--disable-session-crashed-bubble",
            "--fingerprint=12345",
            "--fingerprint-platform=windows",
            "--fingerprint-brand=Chrome",
            "--start-maximized",
        ]
        rep_ok = evaluate_native_chrome_diagnostics(
            profile,
            clean_args,
            process_id=1234,
            window_rect=(0, 0, 1536, 816),
            client_rect=(0, 0, 1520, 728),
            chrome_version="148.0.7778.215",
            supports_memory_flag=False,
        )
        self.assertEqual(rep_ok["overall_score"], 100)
        self.assertEqual(rep_ok["overall_status"], "pass")
        self.assertEqual(rep_ok["launch_mode"], "native")

        # Abnormal window gap >= 160px fails window_geometry
        rep_gap = evaluate_native_chrome_diagnostics(
            profile,
            clean_args,
            process_id=1234,
            window_rect=(0, 0, 1536, 816),
            client_rect=(0, 0, 1200, 728),
            chrome_version="148.0.7778.215",
        )
        self.assertEqual(rep_gap["overall_status"], "fail")
        by_id_gap = {c["id"]: c["status"] for c in rep_gap["checks"]}
        self.assertEqual(by_id_gap["window_geometry"], "fail")

        # --remote-debugging-pipe present fails cdp_devtools_stealth
        rep_pipe = evaluate_native_chrome_diagnostics(
            profile,
            [*clean_args, "--remote-debugging-pipe"],
            process_id=1234,
            window_rect=(0, 0, 1536, 816),
            client_rect=(0, 0, 1520, 728),
            chrome_version="148.0.7778.215",
        )
        by_id_pipe = {c["id"]: c["status"] for c in rep_pipe["checks"]}
        self.assertEqual(by_id_pipe["cdp_devtools_stealth"], "fail")


class TestDiagnosticsSessionAndApi(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        static_dir = Path(__file__).resolve().parent.parent / "static"
        self.server = LocalManagerServer(
            data_dir=Path(self.tmp.name) / "data",
            static_dir=static_dir,
            host="127.0.0.1",
            port=0,
        )
        self.server.start_background()
        self.base = self.server.url
        self.telemetry = {
            "webdriver": False,
            "pluginsLength": 5,
            "windowChromeType": "object",
            "userAgent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/148.0.0.0 Safari/537.36",
            "hardwareConcurrency": 6,
            "deviceMemory": 8,
            "screenWidth": 1600,
            "screenHeight": 900,
            "devicePixelRatio": 1,
            "timezone": "Asia/Ho_Chi_Minh",
            "language": "vi-VN",
            "webglVendor": "Google Inc. (NVIDIA)",
            "webglRenderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Laptop GPU (0x000028E0) Direct3D11 vs_5_0 ps_5_0, D3D11)",
            "webglBlocked": False,
            "canvasToDataUrlNative": True,
            "webglGetParamNative": True,
            "deviceMemoryNative": True,
        }
        self.tls_json = json.dumps(
            {
                "ip": "203.0.113.9",
                "ja3_hash": "j3x",
                "ja3n_hash": "j3nx",
                "ja4": "t13d_ok",
                "akamai_hash": "akx",
                "tls_version": "TLSv1.3",
            }
        )

    def tearDown(self) -> None:
        self.server.shutdown()
        self.tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_single_locked_diagnostics_and_multi_tab_and_rest_api(self) -> None:
        # 1. GET /api/diagnostics/sites
        st, sites_res = self._req("GET", "/api/diagnostics/sites")
        self.assertEqual(st, 200)
        self.assertEqual(len(sites_res["sites"]), 9)

        # 2. Missing profile -> 404
        st, _ = self._req("POST", "/api/profiles/does-not-exist/diagnostics", {})
        self.assertEqual(st, 404)

        # 3. Create single_locked profile and run diagnostics + open multiple tabs via REST API
        st, created = self._req(
            "POST",
            "/api/profiles",
            {
                "name": "Locked Diag Rig",
                "quick": {"tab_mode": "single_locked"},
                "software": {"browser": "chrome", "os": "windows"},
                "hardware": {"hardware_concurrency": 6, "device_memory": 8, "screen_preset": "1600x900"},
            },
        )
        self.assertEqual(st, 201)
        pid = created["profile"]["id"]

        fake_ctx = _FakeDiagContext(self.telemetry, self.tls_json)
        fake_pw = _FakePw(fake_ctx)
        fake_ch = {"installed": True, "version": "148.0.7778.215", "path": "C:/chrome.exe", "supports_memory_flag": False}

        with (
            patch("cloak_manager.launcher.find_installed_chromium", return_value=fake_ch),
            patch("playwright.sync_api.sync_playwright", return_value=fake_pw),
        ):
            st, diag_res = self._req("POST", f"/api/profiles/{pid}/diagnostics", {"include_tls": True})
            self.assertEqual(st, 200)
            rep = diag_res["report"]
            self.assertEqual(rep["overall_score"], 100)
            self.assertEqual(rep["overall_status"], "pass")
            self.assertEqual(rep["tls"]["ja4"], "t13d_ok")
            # Temporary diagnostic tab must be closed while primary remains open
            self.assertEqual(len(fake_ctx.created_pages), 1)
            self.assertTrue(fake_ctx.created_pages[0].closed)
            self.assertFalse(fake_ctx.primary.closed)

            # Open 3 test sites on single_locked profile -> all stay open!
            st, open_res = self._req(
                "POST",
                f"/api/profiles/{pid}/open-test-sites",
                {"site_ids": ["browserscan_bot", "deviceandbrowserinfo"], "extra_urls": ["iphey.com"]},
            )
            self.assertEqual(st, 200)
            self.assertEqual(len(open_res["opened"]), 3)
            self.assertEqual(open_res["errors"], [])
            # First URL reused primary_page; next 2 opened new tabs that were NOT closed by single_locked
            self.assertEqual(len(fake_ctx.created_pages), 3)
            self.assertFalse(fake_ctx.created_pages[1].closed)
            self.assertFalse(fake_ctx.created_pages[2].closed)
            self.assertTrue(fake_ctx.primary.brought_to_front)

            # Invalid URL -> 400
            st, _ = self._req(
                "POST",
                f"/api/profiles/{pid}/open-test-sites",
                {"site_ids": [], "extra_urls": ["javascript:alert(1)"]},
            )
            self.assertEqual(st, 400)

        self.server.app_ctx.sessions.stop_all()

    def test_native_direct_chrome_launch_zero_cdp_via_api(self) -> None:
        st, created = self._req(
            "POST",
            "/api/profiles",
            {
                "name": "Native 0-CDP Profile",
                "quick": {"tab_mode": "single_initial"},
                "connection": {"block_port_scan": "3389;5900"},
                "software": {"browser": "chrome", "os": "windows", "search_engine": "default"},
                "hardware": {"hardware_concurrency": 6, "device_memory": 8, "screen_preset": "1600x900"},
            },
        )
        self.assertEqual(st, 201)
        pid = created["profile"]["id"]

        spawned_cmds: list[list[str]] = []

        class _FakeProc:
            def __init__(self, args: list[str], **_kwargs) -> None:
                self.pid = 4242
                self.rc = None
                spawned_cmds.append(list(args))

            def poll(self):
                return self.rc

            def wait(self, timeout: float | None = None):
                self.rc = 0
                return 0

            def terminate(self) -> None:
                self.rc = 0

            def kill(self) -> None:
                self.rc = -9

        fake_ch = {"installed": True, "version": "148.0.7778.215", "path": "C:/chrome.exe", "supports_memory_flag": False}

        with (
            patch("cloak_manager.launcher.find_installed_chromium", return_value=fake_ch),
            patch("cloak_manager.launcher._get_max_display", return_value=(1536, 816)),
            patch("cloak_manager.launcher._find_windows_for_pid", return_value=[987654]),
            patch("cloak_manager.launcher._focus_hwnd", return_value=True),
            patch("cloak_manager.launcher._close_hwnds_gracefully"),
            patch(
                "cloak_manager.launcher._get_hwnd_geometry",
                return_value=((0, 0, 1536, 816), (0, 0, 1520, 728)),
            ),
            patch("cloak_manager.launcher.subprocess.Popen", side_effect=_FakeProc),
            patch("playwright.sync_api.sync_playwright", side_effect=AssertionError("Playwright must not be called!")),
        ):
            st, launch_res = self._req("POST", f"/api/profiles/{pid}/launch", {})
            self.assertEqual(st, 200)
            self.assertEqual(launch_res["session"]["launch_mode"], "native")
            self.assertEqual(len(spawned_cmds), 1)
            cmd = spawned_cmds[0]
            self.assertNotIn("--remote-debugging-pipe", cmd)
            self.assertIn("--disable-session-crashed-bubble", cmd)
            self.assertIn("--start-maximized", cmd)

            # Diagnostics returns Native 100/100 pass
            st, diag_res = self._req("POST", f"/api/profiles/{pid}/diagnostics", {"include_tls": True})
            self.assertEqual(st, 200)
            rep = diag_res["report"]
            self.assertEqual(rep["launch_mode"], "native")
            self.assertEqual(rep["overall_score"], 100)
            self.assertEqual(rep["overall_status"], "pass")

            # Open test sites spawns Chrome CLI directly with --user-data-dir + URLs
            st, open_res = self._req(
                "POST",
                f"/api/profiles/{pid}/open-test-sites",
                {"site_ids": ["browserinsight", "browserscan_bot"]},
            )
            self.assertEqual(st, 200)
            self.assertEqual(len(open_res["opened"]), 2)
            self.assertEqual(len(spawned_cmds), 2)
            open_cmd = spawned_cmds[1]
            self.assertTrue(any(a.startswith("--user-data-dir=") for a in open_cmd))
            self.assertIn("https://browserinsight.net/vi/", open_cmd)
            self.assertIn("https://www.browserscan.net/bot-detection", open_cmd)

            self.server.app_ctx.sessions.stop_all()


if __name__ == "__main__":
    unittest.main()
