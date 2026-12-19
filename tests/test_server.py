"""Integration tests for LocalManagerServer REST API and static asset serving."""

from __future__ import annotations

import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from cloak_manager.server import LocalManagerServer


class TestServerAPI(unittest.TestCase):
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

    def tearDown(self) -> None:
        self.server.shutdown()
        self.tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_static_and_health(self) -> None:
        with urllib.request.urlopen(f"{self.base}/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            self.assertEqual(resp.status, 200)
            self.assertIn("AntiProfile Manager", html)

        status, health = self._req("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(health["ok"])

    def test_profile_crud_clone_seed_and_cookies(self) -> None:
        status, res = self._req(
            "POST",
            "/api/profiles",
            {
                "name": "FB Account 01",
                "group": "Facebook",
                "software": {"browser": "chrome", "browser_brand": "Chrome", "os": "windows"},
                "hardware": {"seed": 33445, "canvas_mode": "noise", "screen_preset": "1600x900"},
            },
        )
        self.assertEqual(status, 201)
        pid = res["profile"]["id"]
        self.assertEqual(res["profile"]["name"], "FB Account 01")
        self.assertEqual(res["profile"]["software"]["browser"], "chrome")

        # List
        status, listed = self._req("GET", "/api/profiles")
        self.assertEqual(status, 200)
        self.assertEqual(len(listed["profiles"]), 1)

        # Update to Firefox + canvas real
        status, updated = self._req(
            "PUT",
            f"/api/profiles/{pid}",
            {
                "name": "FB Account 01 Updated",
                "software": {"browser": "firefox", "os": "macos_arm"},
                "hardware": {"canvas_mode": "real"},
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["profile"]["hardware"]["canvas_mode"], "real")
        self.assertEqual(updated["profile"]["software"]["browser"], "firefox")
        self.assertEqual(updated["profile"]["software"]["os"], "macos_arm")

        # Pending Cookies Import & Export while stopped
        cookie_json = json.dumps([{"name": "c_user", "value": "10001", "domain": ".facebook.com", "path": "/"}])
        status, imp = self._req("POST", f"/api/profiles/{pid}/cookies", {"raw": cookie_json})
        self.assertEqual(status, 200)
        self.assertEqual(imp["mode"], "pending")
        self.assertEqual(imp["count"], 1)

        status, exp = self._req("GET", f"/api/profiles/{pid}/cookies?format=json")
        self.assertEqual(status, 200)
        self.assertEqual(len(exp["cookies"]), 1)

        # Clone
        status, cloned = self._req("POST", f"/api/profiles/{pid}/clone", {"new_seed": True})
        self.assertEqual(status, 201)
        clone_id = cloned["profile"]["id"]
        self.assertNotEqual(clone_id, pid)

        # Random seed
        status, rseed = self._req("POST", f"/api/profiles/{pid}/random-seed", {})
        self.assertEqual(status, 200)
        self.assertIn("seed", rseed["profile"]["hardware"])

        # Delete both
        status, _ = self._req("DELETE", f"/api/profiles/{pid}")
        self.assertEqual(status, 200)
        status, _ = self._req("DELETE", f"/api/profiles/{clone_id}")
        self.assertEqual(status, 200)

    def test_engine_status_gpus_and_proxy_parse(self) -> None:
        status, eng = self._req("GET", "/api/engine/status")
        self.assertEqual(status, 200)
        self.assertTrue(eng["package_installed"])
        self.assertTrue(eng["keyless"])
        self.assertIn("engines", eng)
        self.assertIn("chrome", eng["engines"])
        self.assertIn("firefox", eng["engines"])
        self.assertTrue(eng["engines"]["chrome"]["installed"])
        self.assertTrue(eng["engines"]["firefox"]["installed"])

        status, gpus = self._req("GET", "/api/engine/gpus?os=windows")
        self.assertEqual(status, 200)
        self.assertGreater(len(gpus["gpus"]), 0)
        self.assertTrue(any(g.get("chrome_cpp_native") and "RTX 4060 Laptop GPU" in g["renderer"] for g in gpus["gpus"]))
        self.assertTrue(any(g.get("camoufox_native") for g in gpus["gpus"]))

        status, parsed = self._req("POST", "/api/proxy/parse", {"raw": "1.2.3.4:8080:usr:pwd"})
        self.assertEqual(status, 200)
        self.assertEqual(parsed["connection"]["proxy_host"], "1.2.3.4")

    def test_workspace_switch_gpm_layout_and_desktop_shortcut(self) -> None:
        from cloak_manager.os_actions import create_desktop_shortcut

        status, ws1 = self._req("GET", "/api/workspace")
        self.assertEqual(status, 200)
        dir1 = Path(ws1["project_dir"])

        # Create profile in project 1 (stored directly as <project_dir>/<uuid> like D:\20gpm)
        status, p1 = self._req(
            "POST",
            "/api/profiles",
            {
                "name": "Proj1 HighRAM",
                "pinned": True,
                "color": "#16a34a",
                "hardware": {"device_memory": 156, "hardware_concurrency": 64},
            },
        )
        self.assertEqual(status, 201)
        pid1 = p1["profile"]["id"]
        self.assertTrue((dir1 / pid1).is_dir())
        self.assertEqual(p1["profile"]["hardware"]["device_memory"], 156)

        # Switch to isolated project 2 directory
        dir2 = Path(self.tmp.name) / "project_two"
        status, ws2 = self._req("POST", "/api/workspace/select", {"project_dir": str(dir2)})
        self.assertEqual(status, 200)
        self.assertEqual(Path(ws2["project_dir"]), dir2.resolve())
        self.assertEqual(ws2["profiles_count"], 0)

        status, listed2 = self._req("GET", "/api/profiles")
        self.assertEqual(status, 200)
        self.assertEqual(len(listed2["profiles"]), 0)

        status, p2 = self._req("POST", "/api/profiles", {"name": "Proj2 Account"})
        self.assertEqual(status, 201)
        pid2 = p2["profile"]["id"]
        self.assertTrue((dir2 / pid2).is_dir())
        self.assertFalse((dir1 / pid2).exists())

        # Desktop shortcut generation (written into temp dir, never polluting real Desktop)
        fake_desktop = Path(self.tmp.name) / "desktop"
        lnk = create_desktop_shortcut(
            profile_id=pid2,
            profile_name="Proj2: Account!",
            project_dir=dir2,
            app_script=Path(__file__).resolve().parent.parent / "app.py",
            desktop_dir=fake_desktop,
        )
        self.assertTrue(lnk.is_file())
        self.assertTrue(lnk.name.endswith(".lnk"))


if __name__ == "__main__":
    unittest.main()
