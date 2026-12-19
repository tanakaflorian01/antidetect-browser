"""Unit tests for profile validation and dual-engine launch options builders."""

from __future__ import annotations

import os
import unittest

from cloak_manager.models import (
    SCREEN_PRESETS,
    build_camoufox_launch_kwargs,
    build_chromium_launch_kwargs,
    build_proxy_dict,
    build_proxy_url,
    default_profile,
    merge_and_validate_profile,
    normalize_os_for_engine,
    resolve_doh_url,
)
from cloak_manager.proxy_relay import LocalSocks5HttpRelay


class TestModels(unittest.TestCase):
    def test_default_profile_and_chromium_kwargs(self) -> None:
        profile = default_profile("Acc 1", seed=42424)
        self.assertEqual(profile["software"]["browser"], "chrome")
        self.assertEqual(profile["hardware"]["screen_preset"], "1600x900")
        self.assertEqual(len(SCREEN_PRESETS), 18)

        kwargs = build_chromium_launch_kwargs(
            profile,
            "./data/profiles/p1/browser_data",
            executable_path="C:/chrome.exe",
            supports_memory_flag=True,
        )
        args = kwargs["args"]
        self.assertEqual(kwargs["headless"], False)
        self.assertEqual(kwargs["no_viewport"], True)
        self.assertIs(kwargs["ignore_default_args"], True)
        self.assertIn("--user-data-dir=./data/profiles/p1/browser_data", args)
        self.assertIn("--no-first-run", args)
        self.assertIn("--no-default-browser-check", args)
        self.assertIn("--remote-debugging-pipe", args)
        self.assertIn("--ignore-gpu-blocklist", args)
        if os.name == "nt":
            self.assertNotIn("--no-sandbox", args)
        self.assertEqual(profile["connection"]["block_port_scan"], "")

        kw_proxy = build_chromium_launch_kwargs(
            profile,
            "./data/profiles/p1/browser_data",
            executable_path="C:/chrome.exe",
            proxy_override={"server": "http://127.0.0.1:50505", "bypass": "localhost,.internal"},
        )
        self.assertIn("--proxy-server=http://127.0.0.1:50505", kw_proxy["args"])
        self.assertIn("--proxy-bypass-list=localhost,.internal", kw_proxy["args"])
        self.assertIn("--disable-session-crashed-bubble", args)

        kw_native = build_chromium_launch_kwargs(
            profile,
            "./data/profiles/p1/browser_data",
            executable_path="C:/chrome.exe",
            max_display=(1536, 816),
            include_debugging_pipe=False,
        )
        self.assertNotIn("--remote-debugging-pipe", kw_native["args"])
        self.assertIn("--disable-session-crashed-bubble", kw_native["args"])
        self.assertIn("--start-maximized", kw_native["args"])
        self.assertIn("--fingerprint=42424", args)
        self.assertIn("--fingerprint-platform=windows", args)
        self.assertIn("--fingerprint-brand=Chrome", args)
        self.assertIn("--fingerprint-hardware-concurrency=6", args)
        self.assertIn("--fingerprint-memory=8", args)
        self.assertIn("--disable-blink-features=WebBluetooth", args)
        self.assertIn("--use-fake-device-for-media-stream=device-count=0", args)
        self.assertIn("--window-size=1600,900", args)
        self.assertFalse(any(a.startswith("--custom-ntp=") for a in args))
        self.assertIn("--disable-non-proxied-udp", args)
        self.assertFalse(any(a.startswith("--disable-spoofing=") for a in args))

    def test_brave_brand_custom_ntp_and_launch_overrides(self) -> None:
        profile = merge_and_validate_profile(
            {
                "name": "Brave Launch Overrides",
                "quick": {"new_tab_url": "https://duckduckgo.com"},
                "software": {"browser": "chrome", "browser_brand": "Brave", "search_engine": "bing", "os": "windows"},
            }
        )
        self.assertEqual(profile["software"]["search_engine"], "bing")
        kwargs = build_chromium_launch_kwargs(
            profile,
            "./p",
            executable_path="C:/chrome.exe",
            window_size_override=(1280, 720),
            window_pos_override=(40, 60),
            window_scale_override=0.8,
            addition_args=["--mute-audio", "--disable-gpu-vsync"],
            extension_paths=["C:/exts/ublock"],
        )
        args = kwargs["args"]
        self.assertIn("--fingerprint-brand=Brave", args)
        self.assertIn("--custom-ntp=https://duckduckgo.com", args)
        self.assertIn("--window-size=1280,720", args)
        self.assertIn("--window-position=40,60", args)
        self.assertIn("--force-device-scale-factor=0.8", args)
        self.assertIn("--load-extension=C:/exts/ublock", args)
        self.assertIn("--mute-audio", args)
        self.assertIn("--disable-gpu-vsync", args)

    def test_chromium_disable_spoofing_doh_and_manual_geo(self) -> None:
        profile = merge_and_validate_profile(
            {
                "name": "Chrome Real Spoof Test",
                "quick": {"block_images": True},
                "connection": {
                    "webrtc_mode": "real",
                    "timezone_from_ip": False,
                    "timezone": "Asia/Ho_Chi_Minh",
                    "geo_mode": "allow",
                    "geo_from_ip": False,
                    "geo_latitude": 10.762622,
                    "geo_longitude": 106.660172,
                    "custom_dns": "8.8.8.8",
                },
                "hardware": {
                    "seed": 77777,
                    "canvas_mode": "real",
                    "client_rect_mode": "real",
                    "webgl_image_mode": "real",
                    "webgl_metadata_mode": "real",
                    "audio_mode": "real",
                    "screen_preset": "custom",
                    "screen_width": 1280,
                    "screen_height": 720,
                    "match_window_size": True,
                },
                "software": {
                    "browser": "chrome",
                    "browser_brand": "Edge",
                    "os": "macos_arm",
                    "font_mode": "real",
                    "auto_locale_from_ip": False,
                    "locale": "vi-VN",
                    "color_scheme": "dark",
                },
            }
        )
        kwargs = build_chromium_launch_kwargs(
            profile,
            "./p",
            executable_path="C:/chrome.exe",
        )
        args = kwargs["args"]
        self.assertIn("--fingerprint-platform=macos", args)
        self.assertIn("--fingerprint-brand=Edge", args)
        self.assertIn("--disable-spoofing=font,audio,canvas,clientrects,gpu", args)

        # WebGL metadata = real must emit gpu in --disable-spoofing even if webgl_image_mode = noise
        p_meta_real = merge_and_validate_profile(
            {
                "name": "Meta Real Independent",
                "hardware": {"webgl_metadata_mode": "real", "webgl_image_mode": "noise"},
                "software": {"browser": "chrome"},
            }
        )
        kw_meta_real = build_chromium_launch_kwargs(p_meta_real, "./p", executable_path="C:/chrome.exe")
        self.assertIn("--disable-spoofing=gpu", kw_meta_real["args"])
        self.assertNotIn("--disable-non-proxied-udp", args)
        self.assertIn("--timezone=Asia/Ho_Chi_Minh", args)
        self.assertIn("--lang=vi-VN", args)
        self.assertIn("--accept-lang=vi-VN", args)
        self.assertIn("--dns-over-https-mode=secure", args)
        self.assertIn("--dns-over-https-templates=https://dns.google/dns-query", args)
        self.assertIn("--blink-settings=imagesEnabled=false", args)
        self.assertEqual(kwargs["permissions"], ["geolocation"])
        self.assertEqual(kwargs["color_scheme"], "dark")
        self.assertEqual(
            kwargs["geolocation"],
            {"latitude": 10.762622, "longitude": 106.660172, "accuracy": 25.0},
        )

    def test_camoufox_hardware_and_software_config(self) -> None:
        profile = merge_and_validate_profile(
            {
                "name": "Custom FF Rig",
                "quick": {
                    "tab_mode": "single_locked",
                    "humanize": True,
                    "disable_coop": False,
                    "block_images": True,
                    "enable_cache": False,
                },
                "connection": {
                    "proxy_enabled": True,
                    "proxy_type": "socks5",
                    "proxy_host": "10.0.0.5",
                    "proxy_port": "1080",
                    "proxy_username": "u@1",
                    "proxy_password": "p=2",
                    "timezone_from_ip": False,
                    "timezone": "Asia/Ho_Chi_Minh",
                    "webrtc_mode": "fixed",
                    "webrtc_ip": "1.2.3.4",
                    "geo_mode": "disabled",
                    "custom_dns": "1.1.1.1",
                },
                "hardware": {
                    "seed": 55112,
                    "screen_preset": "1600x900",
                    "match_window_size": True,
                    "canvas_mode": "noise",
                    "webgl_metadata_mode": "masked",
                    "webgl_vendor": "Google Inc. (NVIDIA)",
                    "webgl_renderer": "ANGLE (NVIDIA, NVIDIA GeForce GTX 980 Direct3D11 vs_5_0 ps_5_0), or similar",
                    "hardware_concurrency": 6,
                    "pin_cpu_cores": True,
                    "hide_media_devices": True,
                    "max_touch_points": 0,
                    "audio_sample_rate": 48000,
                },
                "software": {
                    "browser": "firefox",
                    "os": "macos_intel",
                    "font_mode": "real",
                    "auto_locale_from_ip": False,
                    "locale": "vi-VN",
                    "color_scheme": "dark",
                },
            }
        )
        kwargs = build_camoufox_launch_kwargs(profile, "./profile", max_display=(1920, 1080))
        cfg = kwargs["config"]
        prefs = kwargs["firefox_user_prefs"]

        self.assertEqual(kwargs["os"], "macos")
        self.assertEqual(kwargs["humanize"], True)
        self.assertEqual(kwargs["disable_coop"], False)
        self.assertEqual(kwargs["block_images"], True)
        self.assertEqual(kwargs["enable_cache"], False)
        self.assertEqual(kwargs["canvas_noise"], True)
        self.assertEqual(kwargs["pin_cpu_cores"], True)
        self.assertEqual(kwargs["custom_fonts_only"], True)
        self.assertEqual(kwargs["locale"], "vi-VN")
        self.assertEqual(kwargs["color_scheme"], "dark")
        self.assertEqual(kwargs["window"], (1600, 900))
        self.assertEqual(
            kwargs["webgl_config"],
            (
                "Google Inc. (NVIDIA)",
                "ANGLE (NVIDIA, NVIDIA GeForce GTX 980 Direct3D11 vs_5_0 ps_5_0), or similar",
            ),
        )
        self.assertEqual(
            kwargs["proxy"],
            {"server": "socks5://10.0.0.5:1080", "username": "u@1", "password": "p=2"},
        )
        self.assertEqual(cfg["navigator.hardwareConcurrency"], 6)
        self.assertEqual(cfg["navigator.maxTouchPoints"], 0)
        self.assertEqual(cfg["AudioContext:sampleRate"], 48000)
        self.assertEqual(cfg["mediaDevices:micros"], 0)
        self.assertEqual(cfg["mediaDevices:webcams"], 0)
        self.assertEqual(cfg["timezone"], "Asia/Ho_Chi_Minh")
        self.assertEqual(cfg["webrtc:ipv4"], "1.2.3.4")
        self.assertEqual(prefs["media.navigator.enabled"], False)
        self.assertEqual(prefs["permissions.default.geo"], 2)
        self.assertEqual(prefs["network.trr.mode"], 3)
        self.assertEqual(prefs["network.trr.uri"], "https://cloudflare-dns.com/dns-query")

    def test_block_webgl_and_webrtc_disabled_camoufox(self) -> None:
        profile = merge_and_validate_profile(
            {
                "name": "Hardened",
                "connection": {"webrtc_mode": "disabled"},
                "hardware": {"webgl_metadata_mode": "block", "canvas_mode": "real"},
                "software": {"browser": "firefox"},
            }
        )
        kwargs = build_camoufox_launch_kwargs(profile, "./p")
        self.assertTrue(kwargs["block_webgl"])
        self.assertTrue(kwargs["block_webrtc"])
        self.assertEqual(kwargs["canvas_noise"], False)

    def test_helpers_and_proxy_formatting(self) -> None:
        self.assertEqual(normalize_os_for_engine("macos_intel"), "macos")
        self.assertEqual(normalize_os_for_engine("macos_arm"), "macos")
        self.assertEqual(resolve_doh_url("9.9.9.9"), "https://dns.quad9.net/dns-query")
        self.assertEqual(resolve_doh_url("https://custom.dns/dns-query"), "https://custom.dns/dns-query")
        self.assertIsNone(resolve_doh_url(""))

        conn = {
            "proxy_enabled": True,
            "proxy_type": "http",
            "proxy_host": "127.0.0.1",
            "proxy_port": "8080",
            "proxy_username": "alice",
            "proxy_password": "secret",
            "proxy_bypass": "localhost,.internal",
        }
        self.assertEqual(build_proxy_url(conn), "http://alice:secret@127.0.0.1:8080")
        self.assertEqual(
            build_proxy_dict(conn),
            {
                "server": "http://127.0.0.1:8080",
                "bypass": "localhost,.internal",
                "username": "alice",
                "password": "secret",
            },
        )

    def test_socks_relay_lifecycle(self) -> None:
        relay = LocalSocks5HttpRelay("127.0.0.1", 1080, "user", "pass")
        port = relay.start()
        try:
            self.assertGreater(port, 0)
            self.assertEqual(relay.local_http_url, f"http://127.0.0.1:{port}")
        finally:
            relay.stop()

    def test_high_ram_cpu_remote_port_pin_color_and_custom_gpu(self) -> None:
        profile = merge_and_validate_profile(
            {
                "name": "High Spec Rig",
                "pinned": True,
                "color": "#1a73e8",
                "hardware": {
                    "seed": 88991,
                    "hardware_concurrency": 156,
                    "device_memory": 156,
                    "webgl_metadata_mode": "masked",
                    "webgl_vendor": "Google Inc. (NVIDIA)",
                    "webgl_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 4090 (0x00002684) Direct3D11 vs_5_0 ps_5_0, D3D11)",
                },
                "software": {"browser": "chrome", "os": "windows"},
            }
        )
        self.assertTrue(profile["pinned"])
        self.assertEqual(profile["color"], "#1a73e8")
        self.assertEqual(profile["hardware"]["hardware_concurrency"], 156)
        self.assertEqual(profile["hardware"]["device_memory"], 156)

        ch_kwargs = build_chromium_launch_kwargs(
            profile,
            "./p",
            executable_path="C:/chrome.exe",
            remote_port=9225,
            supports_memory_flag=True,
            chrome_version="150.0.7871.186",
        )
        self.assertIn("--remote-debugging-port=9225", ch_kwargs["args"])
        self.assertIn("--fingerprint-hardware-concurrency=156", ch_kwargs["args"])
        self.assertIn("--fingerprint-memory=156", ch_kwargs["args"])
        self.assertIn("--disable-spoofing=canvas", ch_kwargs["args"])

        # Chrome 148 native C++ GPU aligns to verified seed + clamps 5K window to display
        p148 = merge_and_validate_profile(
            {
                "name": "Chrome 148 Cpp",
                "hardware": {
                    "seed": 50000,
                    "screen_preset": "5120x2880",
                    "canvas_mode": "noise",
                    "webgl_metadata_mode": "masked",
                    "webgl_vendor": "Google Inc. (NVIDIA)",
                    "webgl_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Laptop GPU (0x000028E0) Direct3D11 vs_5_0 ps_5_0, D3D11)",
                },
                "software": {"browser": "chrome", "os": "windows"},
            }
        )
        kw148 = build_chromium_launch_kwargs(
            p148,
            "./p",
            executable_path="C:/chrome.exe",
            max_display=(1536, 864),
            chrome_version="148.0.7778.215",
            supports_memory_flag=False,
        )
        self.assertIn("--fingerprint=10008", kw148["args"])
        self.assertIn("--fingerprinting-client-rects-noise", kw148["args"])
        self.assertIn("--start-maximized", kw148["args"])
        self.assertEqual(kw148["env"]["COMPUTERNAME"], p148["software"]["device_name"])
        self.assertFalse(any(a.startswith("--fingerprint-memory=") for a in kw148["args"]))
        self.assertFalse(any(a.startswith("--disable-spoofing=") for a in kw148["args"]))

        # Custom UA goes via CLI --user-agent (not CDP user_agent), and default geo_mode='prompt' skips CDP geolocation
        p_ua_geo = merge_and_validate_profile(
            {
                "name": "No CDP Overrides",
                "connection": {"geo_mode": "prompt", "geo_from_ip": True},
                "software": {"browser": "chrome", "custom_ua_enabled": True, "user_agent": "CustomUA/1.0"},
            }
        )
        kw_ua = build_chromium_launch_kwargs(
            p_ua_geo,
            "./p",
            executable_path="C:/chrome.exe",
            resolved_geo={"latitude": 35.0, "longitude": 139.0},
        )
        self.assertIn("--user-agent=CustomUA/1.0", kw_ua["args"])
        self.assertNotIn("user_agent", kw_ua)
        self.assertNotIn("geolocation", kw_ua)

        # Fake MediaDevices + ClientRect Real + WebGL Real modes on Camoufox & Chrome
        p_real_media = merge_and_validate_profile(
            {
                "name": "Media & Real Modes",
                "hardware": {
                    "seed": 42424,
                    "mac_address": "86:15:68:2F:EE:26",
                    "canvas_mode": "real",
                    "client_rect_mode": "real",
                    "webgl_image_mode": "real",
                    "audio_mode": "real",
                    "webgl_metadata_mode": "real",
                    "hide_media_devices": False,
                },
                "software": {"browser": "firefox", "os": "windows", "device_name": "DESKTOP-FAKE888"},
            }
        )
        ff_real_kw = build_camoufox_launch_kwargs(p_real_media, "./p")
        self.assertEqual(ff_real_kw["env"]["COMPUTERNAME"], "DESKTOP-FAKE888")
        self.assertNotIn("AudioContext:sampleRate", ff_real_kw.get("config", {}))
        self.assertNotIn("webgl_config", ff_real_kw)
        self.assertEqual(ff_real_kw["config"]["mediaDevices:micros"], 1)
        self.assertIn("DESKTOP-FAKE888", ff_real_kw["config"]["mediaDevices:microphoneLabels"][0])
        self.assertIn("2FEE26", ff_real_kw["config"]["mediaDevices:microphoneLabels"][0])

        ch_real_kw = build_chromium_launch_kwargs(
            p_real_media, "./p", executable_path="C:/chrome.exe", chrome_version="148.0.7778.215"
        )
        self.assertEqual(ch_real_kw["env"]["COMPUTERNAME"], "DESKTOP-FAKE888")
        self.assertNotIn("--fingerprinting-client-rects-noise", ch_real_kw["args"])
        self.assertIn("--use-fake-device-for-media-stream", ch_real_kw["args"])
        self.assertIn("--disable-spoofing=audio,canvas,clientrects,gpu", ch_real_kw["args"])

        # Chrome 150 C++ native GPU aligns seed mod 13 cleanly
        cpp_gpu_profile = merge_and_validate_profile(
            {
                "name": "Chrome 150 Cpp GPU",
                "hardware": {
                    "seed": 50000,
                    "canvas_mode": "block",
                    "webgl_metadata_mode": "masked",
                    "webgl_vendor": "Google Inc. (NVIDIA)",
                    "webgl_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 5060 Ti (0x00002D04) Direct3D11 vs_5_0 ps_5_0, D3D11)",
                },
                "software": {"browser": "chrome", "os": "windows"},
            }
        )
        cpp_kwargs = build_chromium_launch_kwargs(
            cpp_gpu_profile,
            "./p",
            executable_path="C:/chrome.exe",
            chrome_version="150.0.7871.186",
        )
        fp_arg = next(a for a in cpp_kwargs["args"] if a.startswith("--fingerprint="))
        aligned_seed = int(fp_arg.split("=")[1])
        self.assertEqual(aligned_seed % 13, 11)
        self.assertIn("--disable-reading-from-canvas", cpp_kwargs["args"])

        ff_kwargs = build_camoufox_launch_kwargs(profile, "./p", use_webgl_config=False)
        self.assertNotIn("webgl_config", ff_kwargs)
        self.assertNotIn("webGl:vendor", ff_kwargs.get("config", {}))

    def test_invalid_profile_raises(self) -> None:
        with self.assertRaises(ValueError):
            merge_and_validate_profile({"name": "   "})
        with self.assertRaises(ValueError):
            merge_and_validate_profile(
                {"name": "Bad Proxy", "connection": {"proxy_enabled": True, "proxy_host": ""}}
            )
        with self.assertRaises(ValueError):
            merge_and_validate_profile(
                {"name": "Bad Browser", "software": {"browser": "safari"}}
            )
        with self.assertRaises(ValueError):
            merge_and_validate_profile({"name": "Bad Color", "color": "not-a-color"})
        with self.assertRaises(ValueError):
            merge_and_validate_profile({"name": "Over RAM", "hardware": {"device_memory": 1024}})


if __name__ == "__main__":
    unittest.main()
