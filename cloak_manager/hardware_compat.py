"""Hardware, RAM, GPU, screen, OS, and UA compatibility rules, presets, and auto-matching."""

from __future__ import annotations

import copy
import random
from typing import Any

from .camou_compat import is_chrome_cpp_gpu, is_native_camoufox_gpu, list_available_gpus

W3C_CHROME_RAM_BUCKETS = {1, 2, 4, 8}
STANDARD_CPU_COUNTS = {2, 4, 6, 8, 10, 12, 14, 16, 20, 24, 32}
MAC_EXCLUSIVE_SCREEN_PRESETS = {
    "1470x956",
    "1512x982",
    "1536x960",
    "1710x1107",
    "1728x1117",
    "2240x1260",
}
WIN_TYPICAL_SCREEN_PRESETS = {"1366x768", "1536x864", "1600x900"}
OS_LABELS = {
    "windows": "Windows",
    "macos_arm": "Mac (Apple Chip)",
    "macos_intel": "Mac (Intel)",
    "linux": "Linux",
    "android": "Android",
}

_SCREEN_DIMS: dict[str, tuple[int, int]] = {
    "1366x768": (1366, 768),
    "1440x900": (1440, 900),
    "1470x956": (1470, 956),
    "1512x982": (1512, 982),
    "1536x864": (1536, 864),
    "1536x960": (1536, 960),
    "1600x900": (1600, 900),
    "1710x1107": (1710, 1107),
    "1728x1117": (1728, 1117),
    "1920x1080": (1920, 1080),
    "2240x1260": (2240, 1260),
    "2560x1440": (2560, 1440),
    "4096x2160": (4096, 2160),
    "5120x2160": (5120, 2160),
    "5120x2880": (5120, 2880),
    "6016x3384": (6016, 3384),
    "7680x4320": (7680, 4320),
}

HARDWARE_PRESETS: list[dict[str, Any]] = [
    {
        "id": "win_office_uhd",
        "label": "Windows Laptop Văn phòng (Intel UHD 620)",
        "os": "windows",
        "hardware_concurrency": 4,
        "device_memory": 4,
        "screen_preset": "1366x768",
        "screen_width": 1366,
        "screen_height": 768,
        "webgl_vendor": "Google Inc. (Intel)",
        "webgl_renderer": "ANGLE (Intel, Intel(R) UHD Graphics 620 (0x00003EA0) Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "firefox_webgl_vendor": "Google Inc. (Intel)",
        "firefox_webgl_renderer": "ANGLE (Intel, Intel(R) HD Graphics Direct3D11 vs_5_0 ps_5_0), or similar",
    },
    {
        "id": "win_ultrabook_xe",
        "label": "Windows Ultrabook Phổ thông (Intel Iris Xe)",
        "os": "windows",
        "hardware_concurrency": 8,
        "device_memory": 8,
        "screen_preset": "1920x1080",
        "screen_width": 1920,
        "screen_height": 1080,
        "webgl_vendor": "Google Inc. (Intel)",
        "webgl_renderer": "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics (0x0000A7A0) Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "firefox_webgl_vendor": "Google Inc. (Intel)",
        "firefox_webgl_renderer": "ANGLE (Intel, Intel(R) HD Graphics Direct3D11 vs_5_0 ps_5_0), or similar",
    },
    {
        "id": "win_ultrabook_amd",
        "label": "Windows Laptop AMD Ryzen (Radeon Graphics)",
        "os": "windows",
        "hardware_concurrency": 8,
        "device_memory": 8,
        "screen_preset": "1920x1080",
        "screen_width": 1920,
        "screen_height": 1080,
        "webgl_vendor": "Google Inc. (AMD)",
        "webgl_renderer": "ANGLE (AMD, AMD Radeon(TM) Graphics (0x00001638) Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "firefox_webgl_vendor": "Google Inc. (AMD)",
        "firefox_webgl_renderer": "ANGLE (AMD, Radeon R9 200 Series Direct3D11 vs_5_0 ps_5_0), or similar",
    },
    {
        "id": "win_modern_arc",
        "label": "Windows Laptop Core Ultra (Intel Arc)",
        "os": "windows",
        "hardware_concurrency": 16,
        "device_memory": 8,
        "screen_preset": "1920x1080",
        "screen_width": 1920,
        "screen_height": 1080,
        "webgl_vendor": "Google Inc. (Intel)",
        "webgl_renderer": "ANGLE (Intel, Intel(R) Arc(TM) Graphics (0x00007D55) Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "firefox_webgl_vendor": "Google Inc. (Intel)",
        "firefox_webgl_renderer": "ANGLE (Intel, Intel(R) Arc(TM) A750 Graphics Direct3D11 vs_5_0 ps_5_0), or similar",
    },
    {
        "id": "win_gaming_3060",
        "label": "Windows Laptop Gaming (RTX 3060 Laptop)",
        "os": "windows",
        "hardware_concurrency": 12,
        "device_memory": 8,
        "screen_preset": "1920x1080",
        "screen_width": 1920,
        "screen_height": 1080,
        "webgl_vendor": "Google Inc. (NVIDIA)",
        "webgl_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Laptop GPU (0x00002560) Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "firefox_webgl_vendor": "Google Inc. (NVIDIA)",
        "firefox_webgl_renderer": "ANGLE (NVIDIA, NVIDIA GeForce GTX 980 Direct3D11 vs_5_0 ps_5_0), or similar",
    },
    {
        "id": "win_gaming_4060",
        "label": "Windows Laptop Gaming Cao cấp (RTX 4060 Laptop)",
        "os": "windows",
        "hardware_concurrency": 16,
        "device_memory": 8,
        "screen_preset": "1920x1080",
        "screen_width": 1920,
        "screen_height": 1080,
        "webgl_vendor": "Google Inc. (NVIDIA)",
        "webgl_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Laptop GPU (0x000028E0) Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "firefox_webgl_vendor": "Google Inc. (NVIDIA)",
        "firefox_webgl_renderer": "ANGLE (NVIDIA, NVIDIA GeForce GTX 980 Direct3D11 vs_5_0 ps_5_0), or similar",
    },
    {
        "id": "mac_air_m2",
        "label": "MacBook Air M2",
        "os": "macos_arm",
        "hardware_concurrency": 8,
        "device_memory": 8,
        "screen_preset": "1470x956",
        "screen_width": 1470,
        "screen_height": 956,
        "webgl_vendor": "Google Inc. (Apple)",
        "webgl_renderer": "ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)",
        "firefox_webgl_vendor": "Apple",
        "firefox_webgl_renderer": "Apple M1, or similar",
    },
    {
        "id": "mac_pro_m4",
        "label": "MacBook Pro 14 M4",
        "os": "macos_arm",
        "hardware_concurrency": 10,
        "firefox_hardware_concurrency": 8,
        "device_memory": 8,
        "screen_preset": "1512x982",
        "screen_width": 1512,
        "screen_height": 982,
        "webgl_vendor": "Google Inc. (Apple)",
        "webgl_renderer": "ANGLE (Apple, ANGLE Metal Renderer: Apple M4, Unspecified Version)",
        "firefox_webgl_vendor": "Apple",
        "firefox_webgl_renderer": "Apple M1, or similar",
    },
    {
        "id": "mac_intel_pro",
        "label": "MacBook Pro 16 Intel",
        "os": "macos_intel",
        "hardware_concurrency": 8,
        "device_memory": 8,
        "screen_preset": "1536x960",
        "screen_width": 1536,
        "screen_height": 960,
        "webgl_vendor": "",
        "webgl_renderer": "",
        "firefox_webgl_vendor": "Intel Inc.",
        "firefox_webgl_renderer": "Intel(R) HD Graphics, or similar",
    },
    {
        "id": "linux_iris",
        "label": "Linux Desktop/Laptop (Intel Iris Xe)",
        "os": "linux",
        "hardware_concurrency": 8,
        "device_memory": 8,
        "screen_preset": "1920x1080",
        "screen_width": 1920,
        "screen_height": 1080,
        "webgl_vendor": "Google Inc. (Intel)",
        "webgl_renderer": "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics (0x00009A49) Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "firefox_webgl_vendor": "Intel",
        "firefox_webgl_renderer": "Intel(R) HD Graphics, or similar",
    },
]

_PRESET_BY_ID = {p["id"]: p for p in HARDWARE_PRESETS}


def _norm_os_choice(os_choice: str | None) -> str:
    raw = str(os_choice or "windows").strip().lower()
    if raw == "macos":
        return "macos_intel"
    if raw == "macosm":
        return "macos_arm"
    if raw in OS_LABELS:
        return raw
    return "windows"


def _norm_engine_os(os_choice: str) -> str:
    if os_choice in ("macos_intel", "macos_arm", "macos"):
        return "macos"
    if os_choice == "linux":
        return "linux"
    return "windows"


def _generate_device_name(os_choice: str) -> str:
    chars = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    suffix = "".join(random.choice(chars) for _ in range(7))
    if os_choice.startswith("macos"):
        return f"MacBook-{suffix}"
    if os_choice == "linux":
        return f"linux-{suffix.lower()}"
    return f"DESKTOP-{suffix}"


def _generate_mac_address() -> str:
    first = (random.randint(0, 255) & 0xFE) | 0x02
    rest = [random.randint(0, 255) for _ in range(5)]
    return ":".join(f"{b:02X}" for b in [first, *rest])


def _is_device_name_compatible(os_choice: str, device_name: str) -> bool:
    name = (device_name or "").strip().lower()
    if not name:
        return True
    if os_choice == "windows":
        return not (name.startswith("macbook-") or name.startswith("linux-"))
    if os_choice in ("macos_arm", "macos_intel"):
        return not (name.startswith("desktop-") or name.startswith("linux-"))
    if os_choice == "linux":
        return not (name.startswith("desktop-") or name.startswith("macbook-"))
    return True


def _is_power_of_two(n: int) -> bool:
    return n > 0 and (n & (n - 1)) == 0


def _nearest_value(target: int, candidates: list[int]) -> int:
    return min(candidates, key=lambda c: (abs(c - target), -c))


def os_default_hardware(os_choice: str) -> dict[str, Any]:
    """Return realistic default hardware/screen/touch fields for a given OS choice."""
    norm = _norm_os_choice(os_choice)
    if norm == "macos_arm":
        return {
            "screen_preset": "1512x982",
            "screen_width": 1512,
            "screen_height": 982,
            "hardware_concurrency": 8,
            "device_memory": 8,
            "max_touch_points": 0,
        }
    if norm == "macos_intel":
        return {
            "screen_preset": "1536x960",
            "screen_width": 1536,
            "screen_height": 960,
            "hardware_concurrency": 8,
            "device_memory": 8,
            "max_touch_points": 0,
        }
    if norm == "linux":
        return {
            "screen_preset": "1920x1080",
            "screen_width": 1920,
            "screen_height": 1080,
            "hardware_concurrency": 8,
            "device_memory": 8,
            "max_touch_points": 0,
        }
    if norm == "android":
        return {
            "screen_preset": "auto",
            "screen_width": None,
            "screen_height": None,
            "hardware_concurrency": 8,
            "device_memory": 8,
            "max_touch_points": 5,
        }
    return {
        "screen_preset": "1600x900",
        "screen_width": 1600,
        "screen_height": 900,
        "hardware_concurrency": 6,
        "device_memory": 8,
        "max_touch_points": 0,
    }


def list_hardware_presets(
    os_choice: str | None = None,
    browser: str | None = None,
) -> list[dict[str, Any]]:
    """Return hardware presets optionally filtered by OS and tailored to browser engine."""
    br = str(browser or "chrome").strip().lower()
    os_filter = _norm_os_choice(os_choice) if os_choice else None
    out: list[dict[str, Any]] = []
    for item in HARDWARE_PRESETS:
        if os_filter and item["os"] != os_filter:
            continue
        use_ff = br == "firefox"
        out.append(
            {
                "id": item["id"],
                "label": item["label"],
                "os": item["os"],
                "hardware_concurrency": item["firefox_hardware_concurrency"]
                if use_ff and "firefox_hardware_concurrency" in item
                else item["hardware_concurrency"],
                "device_memory": item["device_memory"],
                "screen_preset": item["screen_preset"],
                "screen_width": item["screen_width"],
                "screen_height": item["screen_height"],
                "webgl_vendor": item["firefox_webgl_vendor"] if use_ff else item["webgl_vendor"],
                "webgl_renderer": item["firefox_webgl_renderer"] if use_ff else item["webgl_renderer"],
            }
        )
    return out


def classify_gpu_tier(
    os_choice: str,
    vendor: str = "",
    renderer: str = "",
) -> dict[str, Any]:
    """Classify a GPU/OS pair into a realistic hardware tier with valid CPU/RAM/screen bounds."""
    norm_os = _norm_os_choice(os_choice)
    v = str(vendor or "").strip().lower()
    r = str(renderer or "").strip().lower()
    combined = f"{v} {r}"

    if "apple m4 pro" in r:
        return {
            "tier_id": "apple_m4_pro",
            "label": "Apple M4 Pro",
            "expected_oses": {"macos_arm"},
            "valid_cores": [12, 14],
            "min_cores": 12,
            "max_cores": 14,
            "recommended_cores": 12,
            "valid_ram": [8],
            "recommended_ram": 8,
            "valid_screens": ["1512x982", "1728x1117", "2560x1440", "5120x2880", "6016x3384"],
            "recommended_screen": "1512x982",
            "max_screen_pixels": 6016 * 3384,
            "is_laptop": True,
            "exact_cores": True,
        }
    if "apple m4" in r or "apple m5" in r:
        return {
            "tier_id": "apple_m4_m5",
            "label": "Apple M4 / M5",
            "expected_oses": {"macos_arm"},
            "valid_cores": [8, 10],
            "min_cores": 8,
            "max_cores": 10,
            "recommended_cores": 10,
            "valid_ram": [8],
            "recommended_ram": 8,
            "valid_screens": [
                "1470x956",
                "1512x982",
                "1710x1107",
                "1728x1117",
                "2240x1260",
                "2560x1440",
                "5120x2880",
            ],
            "recommended_screen": "1512x982",
            "max_screen_pixels": 5120 * 2880,
            "is_laptop": True,
            "exact_cores": True,
        }
    if "apple m1" in r or "apple m2" in r or "apple m3" in r or (norm_os == "macos_arm" and not r):
        return {
            "tier_id": "apple_m_base",
            "label": "Apple M1 / M2 / M3",
            "expected_oses": {"macos_arm"},
            "valid_cores": [8],
            "min_cores": 8,
            "max_cores": 12,
            "recommended_cores": 8,
            "valid_ram": [8],
            "recommended_ram": 8,
            "valid_screens": [
                "1440x900",
                "1470x956",
                "1512x982",
                "1710x1107",
                "1728x1117",
                "2240x1260",
                "2560x1440",
            ],
            "recommended_screen": "1470x956",
            "max_screen_pixels": 5120 * 2880,
            "is_laptop": True,
            "exact_cores": bool(r),
        }

    if norm_os == "macos_intel" and ("apple m" not in r):
        return {
            "tier_id": "mac_intel",
            "label": "Mac (Intel)",
            "expected_oses": {"macos_intel"},
            "valid_cores": [4, 6, 8, 12, 16],
            "min_cores": 4,
            "max_cores": 16,
            "recommended_cores": 8,
            "valid_ram": [4, 8],
            "recommended_ram": 8,
            "valid_screens": ["1440x900", "1536x960", "2560x1440", "5120x2880"],
            "recommended_screen": "1536x960",
            "max_screen_pixels": 5120 * 2880,
            "is_laptop": True,
            "exact_cores": False,
        }

    if norm_os == "android":
        return {
            "tier_id": "android_mobile",
            "label": "Android Mobile",
            "expected_oses": {"android"},
            "valid_cores": [4, 6, 8],
            "min_cores": 4,
            "max_cores": 8,
            "recommended_cores": 8,
            "valid_ram": [4, 8],
            "recommended_ram": 8,
            "valid_screens": ["auto"],
            "recommended_screen": "auto",
            "max_screen_pixels": 4096 * 2160,
            "is_laptop": False,
            "exact_cores": False,
        }

    if r:
        is_plain_hd = "hd graphics" in r and "uhd" not in r and "iris" not in r
        if (
            "uhd graphics 620" in r
            or "hd graphics 400" in r
            or "radeon hd 3200" in r
            or "radeon hd 5850" in r
            or "8800 gtx" in r
            or "gtx 480" in r
            or is_plain_hd
        ):
            return {
                "tier_id": "office_basic",
                "label": "Văn phòng / Đồ họa tích hợp cơ bản",
                "expected_oses": {"windows", "linux", "macos_intel"},
                "valid_cores": [2, 4, 6, 8],
                "min_cores": 2,
                "max_cores": 8,
                "recommended_cores": 4,
                "valid_ram": [4, 8],
                "recommended_ram": 4,
                "valid_screens": ["1366x768", "1536x864", "1600x900", "1920x1080"],
                "recommended_screen": "1366x768",
                "max_screen_pixels": 2560 * 1440,
                "is_laptop": True,
                "exact_cores": False,
            }

        if "laptop gpu" in r:
            return {
                "tier_id": "gaming_laptop",
                "label": "Laptop Gaming (GPU rời)",
                "expected_oses": {"windows"},
                "valid_cores": [8, 12, 16, 20, 24],
                "min_cores": 6,
                "max_cores": 24,
                "recommended_cores": 16 if "4060" in r else 12,
                "valid_ram": [8],
                "recommended_ram": 8,
                "valid_screens": ["1536x864", "1600x900", "1920x1080", "2560x1440"],
                "recommended_screen": "1920x1080",
                "max_screen_pixels": 2560 * 1440,
                "is_laptop": True,
                "exact_cores": False,
            }

        if any(
            tok in r
            for tok in (
                "rtx 4090",
                "rtx 4080",
                "rtx 4070",
                "rtx 5080",
                "rtx 5090",
                "rtx 2080 ti",
                "rtx a4000",
                "rtx a5000",
                "rtx a6000",
            )
        ):
            return {
                "tier_id": "workstation_desktop",
                "label": "Workstation / Desktop cao cấp",
                "expected_oses": {"windows", "linux"},
                "valid_cores": [12, 16, 20, 24, 32],
                "min_cores": 8,
                "max_cores": 32,
                "recommended_cores": 16,
                "valid_ram": [8],
                "recommended_ram": 8,
                "valid_screens": ["1920x1080", "2560x1440", "4096x2160", "5120x2160"],
                "recommended_screen": "2560x1440",
                "max_screen_pixels": 5120 * 2880,
                "is_laptop": False,
                "exact_cores": False,
            }

        if any(
            tok in r
            for tok in (
                "gtx 1650",
                "gtx 980",
                "r9 200",
                "rtx 3060",
                "rtx 4060",
                "rtx 5060",
                "rx 6700",
                "rtx 3070",
            )
        ):
            return {
                "tier_id": "mid_desktop",
                "label": "Desktop tầm trung (GPU rời)",
                "expected_oses": {"windows", "linux"},
                "valid_cores": [6, 8, 12, 16, 20, 24],
                "min_cores": 6,
                "max_cores": 24,
                "recommended_cores": 12,
                "valid_ram": [8],
                "recommended_ram": 8,
                "valid_screens": ["1600x900", "1920x1080", "2560x1440", "4096x2160"],
                "recommended_screen": "1920x1080",
                "max_screen_pixels": 4096 * 2160,
                "is_laptop": False,
                "exact_cores": False,
            }

        if any(tok in r for tok in ("arc(tm) graphics", "arc(tm) a750", "radeon 780m")):
            return {
                "tier_id": "modern_mid",
                "label": "Core Ultra / Radeon 780M",
                "expected_oses": {"windows", "linux"},
                "valid_cores": [8, 12, 16, 20],
                "min_cores": 8,
                "max_cores": 20,
                "recommended_cores": 16,
                "valid_ram": [8],
                "recommended_ram": 8,
                "valid_screens": ["1536x864", "1600x900", "1920x1080", "2560x1440"],
                "recommended_screen": "1920x1080",
                "max_screen_pixels": 4096 * 2160,
                "is_laptop": True,
                "exact_cores": False,
            }

        if any(tok in combined for tok in ("iris", "uhd graphics", "radeon(tm) graphics")):
            return {
                "tier_id": "ultrabook_igpu",
                "label": "Ultrabook / Đồ họa tích hợp hiện đại",
                "expected_oses": {"windows", "linux", "macos_intel"},
                "valid_cores": [4, 6, 8, 12, 16],
                "min_cores": 4,
                "max_cores": 16,
                "recommended_cores": 8,
                "valid_ram": [4, 8],
                "recommended_ram": 8,
                "valid_screens": ["1366x768", "1536x864", "1600x900", "1920x1080", "2560x1440"],
                "recommended_screen": "1920x1080",
                "max_screen_pixels": 2560 * 1440,
                "is_laptop": True,
                "exact_cores": False,
            }

    if norm_os == "linux":
        return {
            "tier_id": "linux_general",
            "label": "Linux PC / Laptop",
            "expected_oses": {"linux"},
            "valid_cores": [4, 6, 8, 12, 16],
            "min_cores": 4,
            "max_cores": 24,
            "recommended_cores": 8,
            "valid_ram": [4, 8],
            "recommended_ram": 8,
            "valid_screens": ["1366x768", "1600x900", "1920x1080", "2560x1440"],
            "recommended_screen": "1920x1080",
            "max_screen_pixels": 4096 * 2160,
            "is_laptop": True,
            "exact_cores": False,
        }

    return {
        "tier_id": "windows_general",
        "label": "Windows PC / Laptop",
        "expected_oses": {"windows"},
        "valid_cores": [4, 6, 8, 12, 16, 20, 24],
        "min_cores": 4,
        "max_cores": 24,
        "recommended_cores": 6,
        "valid_ram": [4, 8],
        "recommended_ram": 8,
        "valid_screens": ["1366x768", "1536x864", "1600x900", "1920x1080", "2560x1440"],
        "recommended_screen": "1600x900",
        "max_screen_pixels": 4096 * 2160,
        "is_laptop": True,
        "exact_cores": False,
    }


def _safe_pos_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        num = int(float(value))
    except (TypeError, ValueError):
        return None
    return num if num > 0 else None


def _detect_gpu_os_mismatch(
    os_choice: str,
    vendor: str,
    renderer: str,
    *,
    browser: str = "chrome",
    chrome_version: str | None = None,
) -> str | None:
    v = (vendor or "").strip().lower()
    r = (renderer or "").strip().lower()
    if not r:
        return None
    is_apple = "apple" in v or "apple m" in r or "metal renderer: apple" in r
    is_d3d = "direct3d" in r or "d3d11" in r or "d3d9" in r
    is_mesa = "mesa" in v or "mesa" in r or "llvmpipe" in r or "nouveau" in v or "/pcie/sse2" in r
    is_non_apple_vendor = any(tok in v for tok in ("nvidia", "intel", "amd", "ati")) or any(
        tok in r for tok in ("geforce", "rtx ", "gtx ", "radeon", "iris(", "uhd graphics", "hd graphics", "arc(tm)")
    )

    if os_choice == "windows":
        if is_apple or "metal renderer" in r:
            return "GPU Apple/Metal không tồn tại trên hệ điều hành Windows."
        if is_mesa:
            return "GPU Mesa/OpenGL Linux (llvmpipe/nouveau/PCIe) không khớp Windows."
    elif os_choice == "macos_arm":
        if is_d3d or is_mesa or (is_non_apple_vendor and not is_apple):
            return "Mac (Apple Chip) chỉ dùng GPU Apple Silicon (M1–M5), không dùng GPU Intel/NVIDIA/AMD/Direct3D."
    elif os_choice == "macos_intel":
        if "apple m" in r or "metal renderer: apple" in r or v == "apple" or "google inc. (apple)" in v:
            return "Mac (Intel) không sử dụng chip đồ họa Apple Silicon (M1–M5)."
        if is_d3d or is_mesa:
            return "Mac (Intel) không sử dụng driver Direct3D11/Mesa Linux."
    elif os_choice == "linux":
        if is_apple or "metal renderer" in r:
            return "GPU Apple/Metal không tồn tại trên hệ điều hành Linux."
        if is_d3d:
            native_ok = (
                is_native_camoufox_gpu("linux", vendor, renderer)
                if browser == "firefox"
                else is_chrome_cpp_gpu("linux", vendor, renderer, chrome_version=chrome_version)
            )
            if not native_ok:
                return "GPU Direct3D11 Windows không phù hợp với hệ điều hành Linux (trừ mẫu C++ mặc định của engine)."
    return None


def _pick_native_gpu(
    os_choice: str,
    browser: str,
    *,
    randomize: bool = False,
) -> tuple[str, str]:
    if os_choice == "android":
        return ("", "")
    is_ff = browser == "firefox"
    # Chrome 148 macOS native table only has Apple M2/M4 — leave Auto Seed for macos_intel on Chrome.
    if os_choice == "macos_intel" and not is_ff:
        return ("", "")
    gpus = list_available_gpus(os_choice if os_choice in ("macos_arm", "macos_intel", "linux") else "windows")
    native = [g for g in gpus if (g.get("camoufox_native") if is_ff else g.get("chrome_cpp_native"))]
    if not native:
        return ("", "")
    chosen = random.choice(native) if randomize else native[0]
    return (chosen["vendor"], chosen["renderer"])


def _compute_recommended_patch(
    os_choice: str,
    browser: str,
    hw: dict[str, Any],
    sw: dict[str, Any],
    *,
    chrome_version: str | None = None,
) -> dict[str, Any]:
    """Compute a clean, fully compatible hardware/software patch for the given profile."""
    os_engine = _norm_engine_os(os_choice)
    wmeta_mode = str(hw.get("webgl_metadata_mode") or "masked").lower()
    vendor = str(hw.get("webgl_vendor") or "").strip()
    renderer = str(hw.get("webgl_renderer") or "").strip()

    if wmeta_mode == "masked" and renderer:
        mismatch = _detect_gpu_os_mismatch(
            os_choice, vendor, renderer, browser=browser, chrome_version=chrome_version
        )
        is_native = (
            is_native_camoufox_gpu(os_engine, vendor, renderer)
            if browser == "firefox"
            else is_chrome_cpp_gpu(os_engine, vendor, renderer, chrome_version=chrome_version)
        )
        if mismatch or not is_native:
            vendor, renderer = _pick_native_gpu(os_choice, browser, randomize=False)

    tier = classify_gpu_tier(os_choice, vendor, renderer)
    valid_cores: list[int] = list(tier["valid_cores"])
    valid_ram: list[int] = list(tier["valid_ram"])

    cur_cores = _safe_pos_int(hw.get("hardware_concurrency"))
    if (
        cur_cores is None
        or cur_cores > 32
        or (cur_cores > 1 and cur_cores % 2 != 0)
        or cur_cores not in valid_cores
        and (
            tier.get("exact_cores")
            or cur_cores < tier["min_cores"]
            or cur_cores > tier["max_cores"]
            or cur_cores not in STANDARD_CPU_COUNTS
        )
    ):
        cores = _nearest_value(cur_cores, valid_cores) if cur_cores is not None else tier["recommended_cores"]
    else:
        cores = cur_cores

    cur_ram = _safe_pos_int(hw.get("device_memory"))
    if cur_ram is None or cur_ram > 8 or cur_ram not in W3C_CHROME_RAM_BUCKETS or cur_ram < min(valid_ram):
        ram = 8 if (cores >= 8 and 8 in valid_ram) else tier["recommended_ram"]
    elif (cur_ram <= 2 and os_choice != "android" and cores >= 6) or (cur_ram == 4 and cores >= 12):
        ram = 8
    elif cur_ram == 4 and tier["tier_id"] in ("gaming_laptop", "workstation_desktop", "mid_desktop", "modern_mid", "apple_m_base", "apple_m4_m5", "apple_m4_pro"):
        ram = 8
    else:
        ram = cur_ram

    screen_preset = str(hw.get("screen_preset") or "auto").strip()
    sw_px = _safe_pos_int(hw.get("screen_width"))
    sh_px = _safe_pos_int(hw.get("screen_height"))
    if screen_preset != "auto" and screen_preset in _SCREEN_DIMS:
        sw_px, sh_px = _SCREEN_DIMS[screen_preset]

    screen_bad = False
    if screen_preset == "custom":
        if not sw_px or not sh_px or (os_choice != "android" and (sw_px < 800 or sh_px < 600 or sw_px < sh_px)):
            screen_bad = True
    elif screen_preset != "auto":
        if os_choice in ("windows", "linux") and screen_preset in MAC_EXCLUSIVE_SCREEN_PRESETS:
            screen_bad = True
        elif os_choice in ("macos_arm", "macos_intel") and screen_preset in WIN_TYPICAL_SCREEN_PRESETS:
            screen_bad = True

    if not screen_bad and screen_preset != "auto" and sw_px and sh_px:
        if sw_px * sh_px > tier["max_screen_pixels"]:
            screen_bad = True

    if screen_bad or (os_choice == "android" and screen_preset != "auto"):
        new_preset = tier["recommended_screen"]
        if new_preset == "auto":
            new_w, new_h = None, None
        else:
            new_w, new_h = _SCREEN_DIMS.get(new_preset, (1920, 1080))
    else:
        new_preset = screen_preset
        new_w, new_h = sw_px, sh_px

    cur_dev_name = str(sw.get("device_name") or "").strip()
    new_dev_name = cur_dev_name if _is_device_name_compatible(os_choice, cur_dev_name) else _generate_device_name(os_choice)

    return {
        "hardware": {
            "screen_preset": new_preset,
            "screen_width": new_w,
            "screen_height": new_h,
            "hardware_concurrency": cores,
            "device_memory": ram,
            "webgl_vendor": vendor,
            "webgl_renderer": renderer,
            "allow_js_gpu_fallback": False,
            "max_touch_points": 5 if os_choice == "android" else 0,
        },
        "software": {
            "os": os_choice,
            "device_name": new_dev_name,
        },
    }


def _check_custom_ua(os_choice: str, browser: str, user_agent: str) -> list[dict[str, Any]]:
    ua = (user_agent or "").lower()
    if not ua:
        return []
    issues: list[dict[str, Any]] = []

    os_mismatch_msg = None
    if os_choice == "windows" and ("windows nt" not in ua):
        os_mismatch_msg = "User-Agent tùy chỉnh không chứa 'Windows NT' nhưng OS đang chọn là Windows."
    elif os_choice in ("macos_arm", "macos_intel") and ("mac os x" not in ua and "macintosh" not in ua):
        os_mismatch_msg = f"User-Agent tùy chỉnh không khớp {OS_LABELS[os_choice]}."
    elif os_choice == "linux" and ("linux" not in ua or "android" in ua):
        os_mismatch_msg = "User-Agent tùy chỉnh không khớp hệ điều hành Linux."
    elif os_choice == "android" and "android" not in ua:
        os_mismatch_msg = "User-Agent tùy chỉnh không chứa 'Android' nhưng OS đang chọn là Android."

    if os_mismatch_msg:
        issues.append(
            {
                "code": "UA_OS_MISMATCH",
                "severity": "error",
                "field": "user_agent",
                "tab": "software",
                "title": "User-Agent lệch hệ điều hành",
                "message": os_mismatch_msg,
                "suggestion": "Tắt 'Thay đổi User-Agent' để engine tự sinh chuẩn theo OS, hoặc sửa lại chuỗi UA.",
            }
        )

    br_mismatch_msg = None
    if browser == "chrome" and "firefox/" in ua:
        br_mismatch_msg = "Đang dùng nhân Chrome nhưng User-Agent lại khai báo Firefox."
    elif browser == "firefox" and any(tok in ua for tok in ("chrome/", "crios/", "edg/", "opr/")):
        br_mismatch_msg = "Đang dùng nhân Firefox (Camoufox) nhưng User-Agent lại khai báo Chromium."

    if br_mismatch_msg:
        issues.append(
            {
                "code": "UA_BROWSER_MISMATCH",
                "severity": "error",
                "field": "user_agent",
                "tab": "software",
                "title": "User-Agent lệch nhân trình duyệt",
                "message": br_mismatch_msg,
                "suggestion": "Tắt 'Thay đổi User-Agent' hoặc nhập UA khớp đúng nhân trình duyệt.",
            }
        )
    return issues


def audit_profile_hardware(
    profile: dict[str, Any],
    *,
    chrome_version: str | None = None,
    supports_memory_flag: bool | None = None,
) -> dict[str, Any]:
    """Audit hardware, RAM, GPU, screen, OS, hostname, and UA compatibility without raising."""
    hw = profile.get("hardware") if isinstance(profile.get("hardware"), dict) else {}
    sw = profile.get("software") if isinstance(profile.get("software"), dict) else {}

    browser = str(sw.get("browser") or "chrome").strip().lower()
    if browser not in ("chrome", "firefox"):
        browser = "chrome"
    os_choice = _norm_os_choice(sw.get("os"))
    os_engine = _norm_engine_os(os_choice)

    vendor = str(hw.get("webgl_vendor") or "").strip()
    renderer = str(hw.get("webgl_renderer") or "").strip()
    wmeta_mode = str(hw.get("webgl_metadata_mode") or "masked").strip().lower()
    allow_js_fallback = bool(hw.get("allow_js_gpu_fallback", False))

    tier = classify_gpu_tier(os_choice, vendor if wmeta_mode == "masked" else "", renderer if wmeta_mode == "masked" else "")
    issues: list[dict[str, Any]] = []

    cores = _safe_pos_int(hw.get("hardware_concurrency"))
    ram = _safe_pos_int(hw.get("device_memory"))

    # 1. RAM (device_memory) checks
    if ram is not None:
        if ram > 8:
            if browser == "chrome":
                extra = " và không phải lũy thừa của 2" if not _is_power_of_two(ram) else ""
                if ram > 64:
                    msg = f"RAM {ram} GB vượt xa giới hạn 8 GB của Chrome thật{extra} (rất dễ bị anti-bot đánh dấu giả mạo)."
                else:
                    msg = f"Chrome thật giới hạn navigator.deviceMemory tối đa 8 GB (kể cả máy {ram} GB RAM){extra}."
                issues.append(
                    {
                        "code": "RAM_EXCEEDS_CHROME_SPEC",
                        "severity": "error",
                        "field": "device_memory",
                        "tab": "hardware",
                        "title": f"RAM {ram} GB vượt chuẩn W3C/Chrome (tối đa 8 GB)",
                        "message": msg,
                        "suggestion": f"Điều chỉnh RAM về {tier['recommended_ram']} GB (khuyên dùng 8 GB).",
                    }
                )
            else:
                issues.append(
                    {
                        "code": "RAM_EXCEEDS_CHROME_SPEC",
                        "severity": "warning",
                        "field": "device_memory",
                        "tab": "hardware",
                        "title": f"RAM {ram} GB cao hơn mức phổ biến",
                        "message": f"Thông số RAM {ram} GB vượt quá chuẩn thiết bị phổ thông (1–8 GB).",
                        "suggestion": f"Nên chọn {tier['recommended_ram']} GB để đồng bộ hồ sơ.",
                    }
                )
        elif ram not in W3C_CHROME_RAM_BUCKETS:
            issues.append(
                {
                    "code": "RAM_NON_STANDARD_BUCKET",
                    "severity": "error",
                    "field": "device_memory",
                    "tab": "hardware",
                    "title": f"RAM {ram} GB sai giá trị chuẩn trình duyệt",
                    "message": "Trình duyệt chuẩn W3C chỉ trả về các mức RAM 1, 2, 4 hoặc 8 GB.",
                    "suggestion": f"Đổi RAM sang {tier['recommended_ram']} GB (hoặc 4 GB / 8 GB).",
                }
            )
        else:
            too_low = False
            if ram < min(tier["valid_ram"]):
                too_low = True
            elif os_choice != "android" and ram <= 2 and cores is not None and cores >= 6:
                too_low = True
            elif ram == 4 and cores is not None and cores >= 12:
                too_low = True
            if too_low:
                issues.append(
                    {
                        "code": "RAM_TOO_LOW_FOR_SPEC",
                        "severity": "warning",
                        "field": "device_memory",
                        "tab": "hardware",
                        "title": f"RAM {ram} GB thấp hơn cấu hình CPU/GPU",
                        "message": f"Mức RAM {ram} GB ít hợp lý khi đi kèm CPU {cores or 'Auto'} nhân hoặc nhóm {tier['label']}.",
                        "suggestion": f"Tăng RAM lên {tier['recommended_ram']} GB.",
                    }
                )

        if browser == "chrome" and supports_memory_flag is False and allow_js_fallback:
            issues.append(
                {
                    "code": "RAM_JS_FALLBACK_RISK",
                    "severity": "warning",
                    "field": "device_memory",
                    "tab": "hardware",
                    "title": "Ghi đè RAM bằng JS trên Chrome 148",
                    "message": "Chrome 148 không có cờ C++ --fingerprint-memory; bật JS Fallback sẽ tiêm ghi đè Navigator.prototype.deviceMemory.",
                    "suggestion": "Tắt JS Override để giữ trình duyệt ở chế độ Pure C++.",
                }
            )

    # 2. CPU (hardware_concurrency) checks
    if cores is not None:
        extreme_cpu = False
        if cores > 64:
            extreme_cpu = True
            issues.append(
                {
                    "code": "CPU_EXTREME_HIGH",
                    "severity": "error",
                    "field": "hardware_concurrency",
                    "tab": "hardware",
                    "title": f"CPU {cores} nhân quá cao bất thường",
                    "message": f"Số luồng CPU {cores} nhân (>64) hiếm gặp trên máy cá nhân và rất dễ bị cảnh báo bất thường.",
                    "suggestion": f"Điều chỉnh CPU về {tier['recommended_cores']} nhân (phù hợp {tier['label']}).",
                }
            )
        elif cores > 32:
            issues.append(
                {
                    "code": "CPU_HIGH_HEDT",
                    "severity": "warning",
                    "field": "hardware_concurrency",
                    "tab": "hardware",
                    "title": f"CPU {cores} nhân thuộc phân khúc máy chủ/HEDT",
                    "message": "Mức CPU 33–64 nhân rất hiếm trên laptop hoặc máy văn phòng phổ thông.",
                    "suggestion": f"Cân nhắc đưa CPU về {tier['recommended_cores']} nhân để khớp {tier['label']}.",
                }
            )

        if cores > 1 and cores % 2 != 0:
            issues.append(
                {
                    "code": "CPU_ODD_COUNT",
                    "severity": "error",
                    "field": "hardware_concurrency",
                    "tab": "hardware",
                    "title": f"CPU {cores} nhân là số lẻ bất thường",
                    "message": "CPU máy tính thật hầu như luôn có số luồng chẵn (2, 4, 6, 8, 12, 16, ...).",
                    "suggestion": f"Đổi số CPU sang {_nearest_value(cores, tier['valid_cores'])} nhân.",
                }
            )
        elif cores <= 32 and cores not in STANDARD_CPU_COUNTS:
            issues.append(
                {
                    "code": "CPU_UNCOMMON_COUNT",
                    "severity": "warning",
                    "field": "hardware_concurrency",
                    "tab": "hardware",
                    "title": f"CPU {cores} nhân không phổ biến",
                    "message": f"Mức {cores} luồng ít xuất hiện trên CPU thương mại phổ thông.",
                    "suggestion": f"Nên chọn {_nearest_value(cores, tier['valid_cores'])} nhân.",
                }
            )

        if not extreme_cpu:
            is_apple_exact = bool(tier.get("exact_cores")) and cores not in tier["valid_cores"]
            out_of_tier = cores < tier["min_cores"] or cores > tier["max_cores"]
            if out_of_tier or is_apple_exact:
                severe = (
                    cores > tier["max_cores"] * 1.5
                    or (tier["tier_id"].startswith("apple_") and cores < tier["min_cores"])
                    or (tier["tier_id"] == "workstation_desktop" and cores < tier["min_cores"])
                    or (tier["tier_id"] == "office_basic" and cores >= 16)
                )
                valid_str = ", ".join(str(c) for c in tier["valid_cores"])
                issues.append(
                    {
                        "code": "CPU_GPU_TIER_MISMATCH",
                        "severity": "error" if severe else "warning",
                        "field": "hardware_concurrency",
                        "tab": "hardware",
                        "title": f"CPU {cores} nhân lệch nhóm {tier['label']}",
                        "message": f"Nhóm {tier['label']} thường đi kèm CPU [{valid_str}] nhân.",
                        "suggestion": f"Điều chỉnh CPU về {_nearest_value(cores, tier['valid_cores'])} nhân.",
                    }
                )

    # 3. GPU <-> OS & Engine checks
    gpu_os_err = None
    if wmeta_mode == "masked" and renderer:
        gpu_os_err = _detect_gpu_os_mismatch(
            os_choice, vendor, renderer, browser=browser, chrome_version=chrome_version
        )
        if gpu_os_err:
            issues.append(
                {
                    "code": "GPU_OS_MISMATCH",
                    "severity": "error",
                    "field": "webgl_renderer",
                    "tab": "hardware",
                    "title": f"GPU không khớp {OS_LABELS[os_choice]}",
                    "message": gpu_os_err,
                    "suggestion": "Chọn GPU đúng hệ điều hành hoặc bấm 'Tự động điều chỉnh cho khớp'.",
                }
            )
        else:
            is_native = (
                is_native_camoufox_gpu(os_engine, vendor, renderer)
                if browser == "firefox"
                else is_chrome_cpp_gpu(os_engine, vendor, renderer, chrome_version=chrome_version)
            )
            if not is_native:
                issues.append(
                    {
                        "code": "GPU_NON_NATIVE_ENGINE",
                        "severity": "warning",
                        "field": "webgl_renderer",
                        "tab": "hardware",
                        "title": "GPU nằm ngoài bảng C++ thuần của engine",
                        "message": (
                            f"GPU này không có sẵn trong bảng native C++ của {browser.capitalize()}; "
                            "khi mở sẽ dùng GPU mặc định theo Seed hoặc phải tiêm JS Override."
                        ),
                        "suggestion": "Chọn GPU gắn nhãn [C++ Thuần] hoặc để Tự động theo Seed.",
                    }
                )

    # 4. Screen <-> OS & GPU checks
    screen_preset = str(hw.get("screen_preset") or "auto").strip()
    sw_px = _safe_pos_int(hw.get("screen_width"))
    sh_px = _safe_pos_int(hw.get("screen_height"))
    if screen_preset != "auto" and screen_preset in _SCREEN_DIMS:
        sw_px, sh_px = _SCREEN_DIMS[screen_preset]

    custom_screen_err = False
    if screen_preset == "custom":
        if not sw_px or not sh_px:
            custom_screen_err = True
            issues.append(
                {
                    "code": "SCREEN_CUSTOM_INVALID",
                    "severity": "error",
                    "field": "screen_preset",
                    "tab": "hardware",
                    "title": "Kích thước màn hình tùy chỉnh thiếu thông số",
                    "message": "Khi chọn độ phân giải tùy chỉnh cần nhập đầy đủ cả Chiều rộng và Chiều cao.",
                    "suggestion": f"Chuyển sang preset {tier['recommended_screen']} hoặc nhập đủ W × H.",
                }
            )
        elif os_choice != "android" and (sw_px < 800 or sh_px < 600 or sw_px < sh_px):
            custom_screen_err = True
            issues.append(
                {
                    "code": "SCREEN_CUSTOM_INVALID",
                    "severity": "error",
                    "field": "screen_preset",
                    "tab": "hardware",
                    "title": f"Màn hình {sw_px}×{sh_px} không hợp lệ cho {OS_LABELS[os_choice]}",
                    "message": "Máy tính desktop cần chiều rộng >= 800, chiều cao >= 600 và tỉ lệ ngang (W >= H).",
                    "suggestion": f"Đổi độ phân giải về {tier['recommended_screen']}.",
                }
            )

    if screen_preset != "auto" and not custom_screen_err:
        if os_choice in ("windows", "linux") and screen_preset in MAC_EXCLUSIVE_SCREEN_PRESETS:
            issues.append(
                {
                    "code": "SCREEN_OS_MISMATCH",
                    "severity": "warning",
                    "field": "screen_preset",
                    "tab": "hardware",
                    "title": f"Độ phân giải {screen_preset} đặc trưng của MacBook/iMac",
                    "message": f"Độ phân giải {screen_preset} thường chỉ có trên macOS, ít khớp với {OS_LABELS[os_choice]}.",
                    "suggestion": f"Đổi sang {tier['recommended_screen']} (chuẩn {OS_LABELS[os_choice]}).",
                }
            )
        elif os_choice in ("macos_arm", "macos_intel") and screen_preset in WIN_TYPICAL_SCREEN_PRESETS:
            issues.append(
                {
                    "code": "SCREEN_OS_MISMATCH",
                    "severity": "warning",
                    "field": "screen_preset",
                    "tab": "hardware",
                    "title": f"Độ phân giải {screen_preset} không phổ biến trên Mac",
                    "message": f"Độ phân giải {screen_preset} đặc trưng của laptop Windows, không khớp {OS_LABELS[os_choice]}.",
                    "suggestion": f"Đổi sang {tier['recommended_screen']}.",
                }
            )

        if sw_px and sh_px and sw_px * sh_px > tier["max_screen_pixels"]:
            pixels = sw_px * sh_px
            is_8k = pixels >= 7680 * 4320
            is_5k_on_laptop_or_office = pixels >= 5120 * 2160 and tier["is_laptop"]
            severe = is_8k or is_5k_on_laptop_or_office
            issues.append(
                {
                    "code": "SCREEN_GPU_MISMATCH",
                    "severity": "error" if severe else "warning",
                    "field": "screen_preset",
                    "tab": "hardware",
                    "title": f"Màn hình {sw_px}×{sh_px} quá cao so với {tier['label']}",
                    "message": f"Độ phân giải {sw_px}×{sh_px} không tương xứng với năng lực của nhóm {tier['label']}.",
                    "suggestion": f"Đưa màn hình về {tier['recommended_screen']}.",
                }
            )

    # 5. Device Name <-> OS check
    dev_name = str(sw.get("device_name") or "").strip()
    if dev_name and not _is_device_name_compatible(os_choice, dev_name):
        issues.append(
            {
                "code": "DEVICE_NAME_OS_MISMATCH",
                "severity": "warning",
                "field": "device_name",
                "tab": "software",
                "title": "Tên thiết bị không khớp hệ điều hành",
                "message": f"Tên máy '{dev_name}' mang tiền tố của hệ điều hành khác so với {OS_LABELS[os_choice]}.",
                "suggestion": "Bấm 'Random' ở mục Device name hoặc 'Tự động điều chỉnh cho khớp'.",
            }
        )

    # 6. Custom User-Agent <-> OS & Browser check
    if sw.get("custom_ua_enabled") and sw.get("user_agent"):
        issues.extend(_check_custom_ua(os_choice, browser, str(sw.get("user_agent") or "")))

    # 7. JS Fallback general note (avoid duplicate when RAM_JS_FALLBACK_RISK already emitted)
    has_ram_js = any(i["code"] == "RAM_JS_FALLBACK_RISK" for i in issues)
    if browser == "chrome" and allow_js_fallback and not has_ram_js:
        issues.append(
            {
                "code": "JS_FALLBACK_ENABLED",
                "severity": "warning",
                "field": "allow_js_gpu_fallback",
                "tab": "hardware",
                "title": "Đang bật JS Override trên Chrome",
                "message": "Chế độ Pure C++ an toàn hơn vì không tiêm script ghi đè prototype JS.",
                "suggestion": "Nên tắt tùy chọn JS Override nếu không thực sự cần.",
            }
        )

    error_count = sum(1 for i in issues if i["severity"] == "error")
    warning_count = sum(1 for i in issues if i["severity"] == "warning")
    info_count = sum(1 for i in issues if i["severity"] == "info")
    score = max(0, 100 - error_count * 25 - warning_count * 10)
    if error_count > 0:
        level = "error"
    elif warning_count > 0:
        level = "warning"
    else:
        level = "ok"

    recommended = _compute_recommended_patch(
        os_choice, browser, hw, sw, chrome_version=chrome_version
    )

    return {
        "ok": error_count == 0 and warning_count == 0,
        "level": level,
        "score": score,
        "error_count": error_count,
        "warning_count": warning_count,
        "info_count": info_count,
        "tier": {
            "tier_id": tier["tier_id"],
            "label": tier["label"],
            "valid_cores": list(tier["valid_cores"]),
            "valid_ram": list(tier["valid_ram"]),
            "recommended_screen": tier["recommended_screen"],
        },
        "issues": issues,
        "recommended": recommended,
    }


def recommend_hardware_for_profile(
    profile: dict[str, Any],
    *,
    preset_id: str | None = None,
    randomize: bool = False,
    chrome_version: str | None = None,
) -> dict[str, Any]:
    """Return a clean hardware/software patch matching a preset, random native rig, or auto-fit."""
    hw_in = profile.get("hardware") if isinstance(profile.get("hardware"), dict) else {}
    sw_in = profile.get("software") if isinstance(profile.get("software"), dict) else {}
    browser = str(sw_in.get("browser") or "chrome").strip().lower()
    if browser not in ("chrome", "firefox"):
        browser = "chrome"

    if preset_id:
        preset = _PRESET_BY_ID.get(str(preset_id).strip())
        if not preset:
            raise ValueError(f"Hardware preset không tồn tại: {preset_id}")
        p_os = preset["os"]
        cur_name = str(sw_in.get("device_name") or "").strip()
        dev_name = cur_name if _is_device_name_compatible(p_os, cur_name) else _generate_device_name(p_os)
        use_ff = browser == "firefox"
        return {
            "preset": preset["id"],
            "hardware": {
                "screen_preset": preset["screen_preset"],
                "screen_width": preset["screen_width"],
                "screen_height": preset["screen_height"],
                "hardware_concurrency": preset["firefox_hardware_concurrency"]
                if use_ff and "firefox_hardware_concurrency" in preset
                else preset["hardware_concurrency"],
                "device_memory": preset["device_memory"],
                "webgl_metadata_mode": "masked",
                "webgl_vendor": preset["firefox_webgl_vendor"] if use_ff else preset["webgl_vendor"],
                "webgl_renderer": preset["firefox_webgl_renderer"] if use_ff else preset["webgl_renderer"],
                "allow_js_gpu_fallback": False,
                "max_touch_points": 5 if p_os == "android" else 0,
            },
            "software": {
                "os": p_os,
                "device_name": dev_name,
            },
        }

    os_choice = _norm_os_choice(sw_in.get("os"))
    if randomize:
        vendor, renderer = _pick_native_gpu(os_choice, browser, randomize=True)
        tier = classify_gpu_tier(os_choice, vendor, renderer)
        cores = random.choice(tier["valid_cores"])
        if cores >= 8 and 8 in tier["valid_ram"]:
            ram = 8
        else:
            ram = random.choice(tier["valid_ram"])
        screen_preset = random.choice(tier["valid_screens"])
        if screen_preset == "auto":
            sw_px, sh_px = None, None
        else:
            sw_px, sh_px = _SCREEN_DIMS.get(screen_preset, (1920, 1080))
        return {
            "preset": None,
            "hardware": {
                "seed": random.randint(10000, 99999),
                "mac_address": _generate_mac_address(),
                "screen_preset": screen_preset,
                "screen_width": sw_px,
                "screen_height": sh_px,
                "hardware_concurrency": cores,
                "device_memory": ram,
                "webgl_metadata_mode": "masked",
                "webgl_vendor": vendor,
                "webgl_renderer": renderer,
                "allow_js_gpu_fallback": False,
                "max_touch_points": 5 if os_choice == "android" else 0,
            },
            "software": {
                "os": os_choice,
                "device_name": _generate_device_name(os_choice),
            },
        }

    patch = _compute_recommended_patch(
        os_choice,
        browser,
        copy.deepcopy(hw_in),
        copy.deepcopy(sw_in),
        chrome_version=chrome_version,
    )
    return {"preset": None, **patch}
