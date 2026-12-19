"""Unit and REST API integration tests for hardware/RAM compatibility and auto-matching."""

from __future__ import annotations

import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from cloak_manager.camou_compat import list_available_gpus
from cloak_manager.hardware_compat import (
    audit_profile_hardware,
    list_hardware_presets,
    recommend_hardware_for_profile,
)
from cloak_manager.models import default_profile, merge_and_validate_profile
from cloak_manager.server import LocalManagerServer


class TestHardwareCompat(unittest.TestCase):
    def test_default_profile_passes_audit(self) -> None:
        profile = default_profile("Clean Win", seed=42424)
        audit = audit_profile_hardware(profile, chrome_version="148.0.7778.215", supports_memory_flag=False)
        self.assertTrue(audit["ok"], audit["issues"])
        self.assertEqual(audit["level"], "ok")
        self.assertEqual(audit["score"], 100)
        self.assertEqual(audit["issues"], [])

    def test_detects_real_mismatched_profiles_and_edge_cases(self) -> None:
        # Real user mismatch 1: 128 cores / 32 GB / RTX 3050 Laptop / 5120x2880
        p1 = {
            "hardware": {
                "screen_preset": "5120x2880",
                "screen_width": 5120,
                "screen_height": 2880,
                "hardware_concurrency": 128,
                "device_memory": 32,
                "webgl_metadata_mode": "masked",
                "webgl_vendor": "Google Inc. (NVIDIA)",
                "webgl_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 3050 Laptop GPU (0x000025E2) Direct3D11 vs_5_0 ps_5_0, D3D11)",
            },
            "software": {"browser": "chrome", "os": "windows", "device_name": "DESKTOP-Y77GLQF"},
        }
        a1 = audit_profile_hardware(p1, chrome_version="148.0.7778.215", supports_memory_flag=False)
        codes1 = {i["code"] for i in a1["issues"]}
        self.assertFalse(a1["ok"])
        self.assertEqual(a1["level"], "error")
        self.assertIn("RAM_EXCEEDS_CHROME_SPEC", codes1)
        self.assertIn("CPU_EXTREME_HIGH", codes1)
        self.assertIn("SCREEN_GPU_MISMATCH", codes1)
        self.assertIn("GPU_NON_NATIVE_ENGINE", codes1)

        # Real user mismatch 2: 156 cores / 64 GB / RTX 5060
        p2 = {
            "hardware": {
                "screen_preset": "1600x900",
                "screen_width": 1600,
                "screen_height": 900,
                "hardware_concurrency": 156,
                "device_memory": 64,
                "webgl_metadata_mode": "masked",
                "webgl_vendor": "Google Inc. (NVIDIA)",
                "webgl_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 5060 (0x00002D05) Direct3D11 vs_5_0 ps_5_0, D3D11)",
            },
            "software": {"browser": "chrome", "os": "windows"},
        }
        a2 = audit_profile_hardware(p2, chrome_version="148.0.7778.215", supports_memory_flag=False)
        codes2 = {i["code"] for i in a2["issues"]}
        self.assertIn("RAM_EXCEEDS_CHROME_SPEC", codes2)
        self.assertIn("CPU_EXTREME_HIGH", codes2)

        # Odd cores + non-standard RAM bucket
        a_odd = audit_profile_hardware(
            {
                "hardware": {"hardware_concurrency": 7, "device_memory": 6},
                "software": {"browser": "chrome", "os": "windows"},
            }
        )
        codes_odd = {i["code"] for i in a_odd["issues"]}
        self.assertIn("CPU_ODD_COUNT", codes_odd)
        self.assertIn("RAM_NON_STANDARD_BUCKET", codes_odd)

        # RAM 16 GB on Chrome
        a_ram16 = audit_profile_hardware(
            {
                "hardware": {"hardware_concurrency": 8, "device_memory": 16},
                "software": {"browser": "chrome", "os": "windows"},
            }
        )
        self.assertEqual(a_ram16["level"], "error")
        self.assertIn("RAM_EXCEEDS_CHROME_SPEC", {i["code"] for i in a_ram16["issues"]})

        # Apple M4 on macos_intel
        a_m4_intel = audit_profile_hardware(
            {
                "hardware": {
                    "webgl_metadata_mode": "masked",
                    "webgl_vendor": "Google Inc. (Apple)",
                    "webgl_renderer": "ANGLE (Apple, ANGLE Metal Renderer: Apple M4, Unspecified Version)",
                },
                "software": {"browser": "chrome", "os": "macos_intel"},
            }
        )
        self.assertIn("GPU_OS_MISMATCH", {i["code"] for i in a_m4_intel["issues"]})

        # RTX 4060 Laptop on macos_arm
        a_rtx_mac = audit_profile_hardware(
            {
                "hardware": {
                    "webgl_metadata_mode": "masked",
                    "webgl_vendor": "Google Inc. (NVIDIA)",
                    "webgl_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Laptop GPU (0x000028E0) Direct3D11 vs_5_0 ps_5_0, D3D11)",
                },
                "software": {"browser": "chrome", "os": "macos_arm"},
            }
        )
        self.assertIn("GPU_OS_MISMATCH", {i["code"] for i in a_rtx_mac["issues"]})

        # Screen mismatches
        a_mac_scr_win = audit_profile_hardware(
            {
                "hardware": {"screen_preset": "1512x982", "screen_width": 1512, "screen_height": 982},
                "software": {"browser": "chrome", "os": "windows"},
            }
        )
        self.assertIn("SCREEN_OS_MISMATCH", {i["code"] for i in a_mac_scr_win["issues"]})

        a_win_scr_mac = audit_profile_hardware(
            {
                "hardware": {"screen_preset": "1366x768", "screen_width": 1366, "screen_height": 768},
                "software": {"browser": "chrome", "os": "macos_arm"},
            }
        )
        self.assertIn("SCREEN_OS_MISMATCH", {i["code"] for i in a_win_scr_mac["issues"]})

        # Device name mismatch
        a_dev = audit_profile_hardware(
            {"hardware": {}, "software": {"browser": "chrome", "os": "macos_arm", "device_name": "DESKTOP-XYZ1234"}}
        )
        self.assertIn("DEVICE_NAME_OS_MISMATCH", {i["code"] for i in a_dev["issues"]})

        # Custom UA OS mismatch & browser mismatch
        a_ua_os = audit_profile_hardware(
            {
                "hardware": {},
                "software": {
                    "browser": "chrome",
                    "os": "macos_arm",
                    "custom_ua_enabled": True,
                    "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/148.0.0.0 Safari/537.36",
                },
            }
        )
        self.assertIn("UA_OS_MISMATCH", {i["code"] for i in a_ua_os["issues"]})

        a_ua_br = audit_profile_hardware(
            {
                "hardware": {},
                "software": {
                    "browser": "chrome",
                    "os": "windows",
                    "custom_ua_enabled": True,
                    "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:130.0) Gecko/20100101 Firefox/130.0",
                },
            }
        )
        self.assertIn("UA_BROWSER_MISMATCH", {i["code"] for i in a_ua_br["issues"]})

    def test_chrome_148_native_linux_iris_xe_not_flagged(self) -> None:
        profile = {
            "hardware": {
                "screen_preset": "1920x1080",
                "screen_width": 1920,
                "screen_height": 1080,
                "hardware_concurrency": 8,
                "device_memory": 8,
                "webgl_metadata_mode": "masked",
                "webgl_vendor": "Google Inc. (Intel)",
                "webgl_renderer": "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics (0x00009A49) Direct3D11 vs_5_0 ps_5_0, D3D11)",
            },
            "software": {"browser": "chrome", "os": "linux", "device_name": "linux-abc1234"},
        }
        audit = audit_profile_hardware(profile, chrome_version="148.0.7778.215", supports_memory_flag=False)
        self.assertTrue(audit["ok"], audit["issues"])
        self.assertEqual(audit["score"], 100)

    def test_macos_gpu_catalog_split(self) -> None:
        arm_gpus = list_available_gpus("macos_arm")
        intel_gpus = list_available_gpus("macos_intel")
        self.assertGreater(len(arm_gpus), 0)
        self.assertGreater(len(intel_gpus), 0)
        self.assertTrue(all("apple" in g["vendor"].lower() or "apple m" in g["renderer"].lower() for g in arm_gpus))
        self.assertTrue(all("apple m" not in g["renderer"].lower() for g in intel_gpus))

    def test_all_presets_autofit_and_randomize_produce_score_100(self) -> None:
        # 1. Every preset across both chrome and firefox
        for browser in ("chrome", "firefox"):
            presets = list_hardware_presets(browser=browser)
            self.assertGreaterEqual(len(presets), 10)
            for preset in presets:
                base = {"software": {"browser": browser}}
                rec = recommend_hardware_for_profile(base, preset_id=preset["id"], chrome_version="148.0.7778.215")
                merged = {
                    "hardware": rec["hardware"],
                    "software": {**base["software"], **rec["software"]},
                }
                audit = audit_profile_hardware(merged, chrome_version="148.0.7778.215", supports_memory_flag=False)
                self.assertTrue(audit["ok"], f"{browser}/{preset['id']}: {audit['issues']}")
                self.assertEqual(audit["error_count"], 0)
                self.assertEqual(audit["warning_count"], 0)
                self.assertEqual(audit["score"], 100)

        # 2. Randomize across all OS x browser combinations
        for os_choice in ("windows", "macos_arm", "macos_intel", "linux", "android"):
            for browser in ("chrome", "firefox"):
                for _ in range(5):
                    base = {"software": {"browser": browser, "os": os_choice}}
                    rec = recommend_hardware_for_profile(base, randomize=True, chrome_version="148.0.7778.215")
                    merged = {
                        "hardware": rec["hardware"],
                        "software": {**base["software"], **rec["software"]},
                    }
                    audit = audit_profile_hardware(merged, chrome_version="148.0.7778.215", supports_memory_flag=False)
                    self.assertTrue(audit["ok"], f"randomize {os_choice}/{browser}: {audit['issues']}")
                    self.assertEqual(audit["score"], 100)

        # 3. Auto-fit fixes severely broken profile
        broken = {
            "hardware": {
                "screen_preset": "5120x2880",
                "screen_width": 5120,
                "screen_height": 2880,
                "hardware_concurrency": 128,
                "device_memory": 32,
                "webgl_metadata_mode": "masked",
                "webgl_vendor": "Google Inc. (NVIDIA)",
                "webgl_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 3050 Laptop GPU (0x000025E2) Direct3D11 vs_5_0 ps_5_0, D3D11)",
                "allow_js_gpu_fallback": True,
            },
            "software": {"browser": "chrome", "os": "macos_arm", "device_name": "DESKTOP-BAD1234"},
        }
        rec = recommend_hardware_for_profile(broken, chrome_version="148.0.7778.215")
        fixed = {
            "hardware": {**broken["hardware"], **rec["hardware"]},
            "software": {**broken["software"], **rec["software"]},
        }
        audit_fixed = audit_profile_hardware(fixed, chrome_version="148.0.7778.215", supports_memory_flag=False)
        self.assertTrue(audit_fixed["ok"], audit_fixed["issues"])
        self.assertEqual(audit_fixed["score"], 100)

    def test_merge_and_validate_profile_os_defaults(self) -> None:
        mac_prof = merge_and_validate_profile({"name": "Mac Auto", "software": {"os": "macos_arm"}})
        self.assertEqual(mac_prof["hardware"]["screen_preset"], "1512x982")
        self.assertEqual(mac_prof["hardware"]["hardware_concurrency"], 8)
        self.assertEqual(mac_prof["hardware"]["device_memory"], 8)
        self.assertTrue(mac_prof["software"]["device_name"].startswith("MacBook-"))

        mac_explicit = merge_and_validate_profile(
            {
                "name": "Mac Explicit",
                "software": {"os": "macos_arm", "device_name": "MacBook-CUSTOM1"},
                "hardware": {"screen_preset": "1470x956", "hardware_concurrency": 10, "device_memory": 4},
            }
        )
        self.assertEqual(mac_explicit["hardware"]["screen_preset"], "1470x956")
        self.assertEqual(mac_explicit["hardware"]["hardware_concurrency"], 10)
        self.assertEqual(mac_explicit["hardware"]["device_memory"], 4)
        self.assertEqual(mac_explicit["software"]["device_name"], "MacBook-CUSTOM1")


class TestHardwareApiEndpoints(unittest.TestCase):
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

    def test_hardware_presets_check_recommend_and_profile_audit(self) -> None:
        st, presets_res = self._req("GET", "/api/hardware/presets?os=macos_arm&browser=chrome")
        self.assertEqual(st, 200)
        self.assertTrue(len(presets_res["presets"]) >= 2)
        self.assertTrue(all(p["os"] == "macos_arm" for p in presets_res["presets"]))

        bad_payload = {
            "name": "Bad Rig",
            "hardware": {"hardware_concurrency": 128, "device_memory": 32, "screen_preset": "5120x2880"},
            "software": {"browser": "chrome", "os": "windows"},
        }
        st, chk = self._req("POST", "/api/hardware/check", bad_payload)
        self.assertEqual(st, 200)
        self.assertFalse(chk["audit"]["ok"])
        self.assertGreater(chk["audit"]["error_count"], 0)

        st, rec = self._req("POST", "/api/hardware/recommend", {"profile": bad_payload})
        self.assertEqual(st, 200)
        self.assertTrue(rec["audit"]["ok"], rec["audit"]["issues"])
        self.assertEqual(rec["audit"]["score"], 100)

        # POST / PUT / GET profiles return hardware_audit
        st, created = self._req("POST", "/api/profiles", bad_payload)
        self.assertEqual(st, 201)
        self.assertIn("hardware_audit", created)
        self.assertFalse(created["hardware_audit"]["ok"])
        pid = created["profile"]["id"]

        st, listed = self._req("GET", "/api/profiles")
        self.assertEqual(st, 200)
        self.assertIn("hardware_audit", listed["profiles"][0])
        self.assertFalse(listed["profiles"][0]["hardware_audit"]["ok"])

        st, updated = self._req(
            "PUT",
            f"/api/profiles/{pid}",
            {"hardware": rec["hardware"], "software": rec["software"]},
        )
        self.assertEqual(st, 200)
        self.assertTrue(updated["hardware_audit"]["ok"], updated["hardware_audit"]["issues"])


if __name__ == "__main__":
    unittest.main()
