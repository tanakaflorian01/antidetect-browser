"""Profile data schema, defaults, validation, and dual-engine launch builders."""

from __future__ import annotations

import copy
import hashlib
import os
import random
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .camou_compat import resolve_chrome_cpp_gpu_seed
from .hardware_compat import (
    audit_profile_hardware,
    list_hardware_presets,
    os_default_hardware,
    recommend_hardware_for_profile,
)

SEED_MIN = 10000
SEED_MAX = 99999

VALID_BROWSERS = {"chrome", "firefox"}
VALID_BRANDS = {"Chrome", "Edge", "Opera", "Brave", "Vivaldi"}
VALID_OS_CHOICES = {"windows", "macos_intel", "macos_arm", "linux", "android"}
VALID_TAB_MODES = {"single_initial", "single_locked", "normal"}
VALID_PROXY_TYPES = {"http", "https", "socks5"}
VALID_WEBRTC_MODES = {"base_on_ip", "fixed", "real", "disabled", "auto", "manual", "block"}
VALID_GEO_MODES = {"prompt", "allow", "disabled"}
VALID_CANVAS_MODES = {"auto", "noise", "real", "block"}
VALID_NOISE_REAL = {"noise", "real"}
VALID_WEBGL_META_MODES = {"masked", "real", "block"}
VALID_FONT_MODES = {"masked", "real"}
VALID_COLOR_SCHEMES = {"", "no-override", "light", "dark"}
VALID_SEARCH_ENGINES = {"google", "bing", "duckduckgo", "coccoc", "yahoo", "default"}
VALID_AUDIO_RATES = {44100, 48000, 96000}

SCREEN_PRESETS: dict[str, tuple[int, int] | None] = {
    "auto": None,
    "1366x768": (1366, 768),
    "1536x864": (1536, 864),
    "1600x900": (1600, 900),
    "1920x1080": (1920, 1080),
    "2560x1440": (2560, 1440),
    "4096x2160": (4096, 2160),
    "5120x2160": (5120, 2160),
    "5120x2880": (5120, 2880),
    "6016x3384": (6016, 3384),
    "7680x4320": (7680, 4320),
    "1440x900": (1440, 900),
    "1470x956": (1470, 956),
    "1512x982": (1512, 982),
    "1536x960": (1536, 960),
    "1710x1107": (1710, 1107),
    "1728x1117": (1728, 1117),
    "2240x1260": (2240, 1260),
}

_DOH_MAP = {
    "8.8.8.8": "https://dns.google/dns-query",
    "8.8.4.4": "https://dns.google/dns-query",
    "1.1.1.1": "https://cloudflare-dns.com/dns-query",
    "1.0.0.1": "https://cloudflare-dns.com/dns-query",
    "9.9.9.9": "https://dns.quad9.net/dns-query",
}

_LOCALE_RE = re.compile(r"^[A-Za-z0-9_,-]{2,64}$")
_TIMEZONE_RE = re.compile(r"^[A-Za-z0-9_/+.-]{1,64}$")
_IPV4_OR_HOST_RE = re.compile(r"^[A-Za-z0-9.:-]{1,64}$")
_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def generate_seed() -> int:
    return random.randint(SEED_MIN, SEED_MAX)


def generate_device_name(os_choice: str = "windows") -> str:
    chars = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    suffix = "".join(random.choice(chars) for _ in range(7))
    if os_choice.startswith("macos"):
        return f"MacBook-{suffix}"
    if os_choice == "linux":
        return f"linux-{suffix.lower()}"
    return f"DESKTOP-{suffix}"


def generate_mac_address() -> str:
    # Locally administered unicast MAC address (bit 1 set, bit 0 clear in first byte)
    first = (random.randint(0, 255) & 0xFE) | 0x02
    rest = [random.randint(0, 255) for _ in range(5)]
    return ":".join(f"{b:02X}" for b in [first, *rest])


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def resolve_doh_url(dns_input: str) -> str | None:
    cleaned = (dns_input or "").strip()
    if not cleaned:
        return None
    if cleaned.startswith("https://"):
        return cleaned
    return _DOH_MAP.get(cleaned)


def normalize_os_for_engine(os_choice: str) -> str:
    """Map UI OS choices (`macos_intel`, `macos_arm`) to engine OS (`macos`)."""
    if os_choice in ("macos_intel", "macos_arm", "macos"):
        return "macos"
    if os_choice == "linux":
        return "linux"
    return "windows"


def default_profile(
    name: str = "Tài khoản mới",
    *,
    profile_id: str | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    now_iso = utc_now_iso()
    return {
        "id": profile_id or str(uuid.uuid4()),
        "name": name.strip() or "Tài khoản mới",
        "group": "Default group",
        "group_id": "",
        "account_label": "",
        "notes": "",
        "task_bar_title": "",
        "tags": [],
        "pinned": False,
        "color": "",
        "is_deleted": False,
        "deleted_at": None,
        "start_url": "chrome://newtab",
        "created_at": now_iso,
        "updated_at": now_iso,
        "last_opened_at": None,
        "quick": {
            "tab_mode": "single_initial",
            "new_tab_url": "chrome://newtab",
            "humanize": False,
            "disable_coop": True,
            "block_images": False,
            "enable_cache": True,
        },
        "connection": {
            "proxy_enabled": False,
            "proxy_type": "http",
            "proxy_host": "",
            "proxy_port": "",
            "proxy_username": "",
            "proxy_password": "",
            "proxy_bypass": "",
            "webrtc_mode": "base_on_ip",
            "webrtc_ip": "",
            "timezone_from_ip": True,
            "timezone": "",
            "geo_mode": "prompt",
            "geo_from_ip": True,
            "geo_latitude": None,
            "geo_longitude": None,
            "block_port_scan": "",
            "custom_dns": "",
            "static_bypass_extensions": "",
        },
        "hardware": {
            "seed": seed if seed is not None else generate_seed(),
            "screen_preset": "1600x900",
            "screen_width": 1600,
            "screen_height": 900,
            "match_window_size": True,
            "canvas_mode": "noise",
            "client_rect_mode": "noise",
            "webgl_image_mode": "noise",
            "audio_mode": "noise",
            "audio_sample_rate": None,
            "webgl_metadata_mode": "masked",
            "webgl_vendor": "",
            "webgl_renderer": "",
            "allow_js_gpu_fallback": False,
            "hardware_concurrency": 6,
            "device_memory": 8,
            "pin_cpu_cores": False,
            "bluetooth_enabled": False,
            "hide_media_devices": True,
            "max_touch_points": 0,
            "mac_address": generate_mac_address(),
        },
        "software": {
            "browser": "chrome",
            "browser_brand": "Chrome",
            "browser_version": "",
            "search_engine": "google",
            "os": "windows",
            "custom_ua_enabled": False,
            "user_agent": "",
            "font_mode": "masked",
            "auto_locale_from_ip": True,
            "locale": "",
            "device_name": generate_device_name("windows"),
            "color_scheme": "",
        },
    }


def _to_optional_int(value: Any, *, minimum: int | None = None, maximum: int | None = None) -> int | None:
    if value is None or value == "":
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Giá trị số nguyên không hợp lệ: {value!r}") from exc
    if minimum is not None and parsed < minimum:
        raise ValueError(f"Giá trị {parsed} phải >= {minimum}")
    if maximum is not None and parsed > maximum:
        raise ValueError(f"Giá trị {parsed} phải <= {maximum}")
    return parsed


def _to_optional_float(value: Any, *, minimum: float | None = None, maximum: float | None = None) -> float | None:
    if value is None or value == "":
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Giá trị số thực không hợp lệ: {value!r}") from exc
    if minimum is not None and parsed < minimum:
        raise ValueError(f"Giá trị {parsed} phải >= {minimum}")
    if maximum is not None and parsed > maximum:
        raise ValueError(f"Giá trị {parsed} phải <= {maximum}")
    return parsed


def _clean_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value).strip()


def compute_profile_hardware_seed(hardware: dict[str, Any], software: dict[str, Any]) -> int:
    """Derive a stable 32-bit unsigned fingerprint seed from seed, MAC address, and device name."""
    seed_val = str(hardware.get("seed") or SEED_MIN)
    mac_val = str(hardware.get("mac_address") or "").strip().upper()
    dev_val = str(software.get("device_name") or "").strip()
    digest = hashlib.sha256(f"{seed_val}|{mac_val}|{dev_val}".encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") or 1


def build_profile_process_env(software: dict[str, Any]) -> dict[str, str] | None:
    """Return process env overrides so spawned browser processes inherit fake device_name."""
    device_name = _clean_str(software.get("device_name"))
    if not device_name:
        return None
    env = dict(os.environ)
    env["COMPUTERNAME"] = device_name
    env["USERDOMAIN"] = device_name
    env["HOSTNAME"] = device_name
    return env


def merge_and_validate_profile(
    raw: dict[str, Any],
    *,
    existing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate and normalize profile input, merging onto existing or defaults."""
    base = copy.deepcopy(existing) if existing is not None else default_profile()

    if "name" in raw:
        name = _clean_str(raw.get("name"))
        if not name:
            raise ValueError("Tên profile không được để trống")
        base["name"] = name[:120]
    if "group" in raw:
        base["group"] = _clean_str(raw.get("group"), "Default group")[:60] or "Default group"
    if "group_id" in raw:
        base["group_id"] = _clean_str(raw.get("group_id"))[:80]
    if "account_label" in raw:
        base["account_label"] = _clean_str(raw.get("account_label"))[:160]
    if "task_bar_title" in raw:
        base["task_bar_title"] = _clean_str(raw.get("task_bar_title"))[:120]
    if "notes" in raw:
        base["notes"] = str(raw.get("notes") or "").strip()[:2000]
    if "tags" in raw and isinstance(raw.get("tags"), list):
        base["tags"] = [str(t) for t in raw["tags"]][:20]
    if "is_deleted" in raw:
        base["is_deleted"] = bool(raw.get("is_deleted"))
    if "deleted_at" in raw:
        base["deleted_at"] = raw.get("deleted_at")
    if "pinned" in raw:
        base["pinned"] = bool(raw.get("pinned"))
    if "color" in raw:
        col = _clean_str(raw.get("color"))
        if col and not _COLOR_RE.fullmatch(col):
            raise ValueError("Mã màu không hợp lệ (dùng #RRGGBB)")
        base["color"] = col
    if "start_url" in raw:
        url = _clean_str(raw.get("start_url"), "chrome://newtab")
        if url.lower() in ("local", "local:newtab"):
            base["start_url"] = "chrome://newtab"
        else:
            if url and not url.startswith(("http://", "https://", "about:", "data:", "file:", "chrome:")) and "://" not in url:
                url = f"https://{url}"
            base["start_url"] = url or "chrome://newtab"
    base["updated_at"] = utc_now_iso()

    # Quick section
    quick_in = raw.get("quick") if isinstance(raw.get("quick"), dict) else {}
    quick = base["quick"]
    if "tab_mode" in quick_in:
        tm = _clean_str(quick_in["tab_mode"], "single_initial")
        if tm not in VALID_TAB_MODES:
            raise ValueError(f"tab_mode không hợp lệ: {tm}")
        quick["tab_mode"] = tm
    if "new_tab_url" in quick_in:
        ntu = _clean_str(quick_in["new_tab_url"])
        if ntu.lower() in ("local", "local:newtab"):
            ntu = "chrome://newtab"
        elif ntu and not ntu.startswith(("http://", "https://", "about:", "chrome:", "file:")) and "://" not in ntu:
            ntu = f"https://{ntu}"
        quick["new_tab_url"] = ntu or "chrome://newtab"
    for bool_key in ("humanize", "disable_coop", "block_images", "enable_cache"):
        if bool_key in quick_in:
            quick[bool_key] = bool(quick_in[bool_key])

    # Connection section
    conn_in = raw.get("connection") if isinstance(raw.get("connection"), dict) else {}
    conn = base["connection"]
    if "proxy_enabled" in conn_in:
        conn["proxy_enabled"] = bool(conn_in["proxy_enabled"])
    if "proxy_type" in conn_in:
        pt = _clean_str(conn_in["proxy_type"], "http").lower()
        if pt not in VALID_PROXY_TYPES:
            raise ValueError(f"Loại proxy không hợp lệ: {pt}")
        conn["proxy_type"] = pt
    for key in ("proxy_host", "proxy_username", "proxy_password", "proxy_bypass", "block_port_scan", "custom_dns", "static_bypass_extensions"):
        if key in conn_in:
            conn[key] = _clean_str(conn_in[key])
    if "proxy_port" in conn_in:
        port_raw = _clean_str(conn_in["proxy_port"])
        conn["proxy_port"] = str(_to_optional_int(port_raw, minimum=1, maximum=65535)) if port_raw else ""
    if "webrtc_mode" in conn_in:
        wm = _clean_str(conn_in["webrtc_mode"], "base_on_ip").lower()
        alias_map = {"auto": "base_on_ip", "manual": "fixed", "block": "disabled"}
        wm = alias_map.get(wm, wm)
        if wm not in VALID_WEBRTC_MODES:
            raise ValueError(f"webrtc_mode không hợp lệ: {wm}")
        conn["webrtc_mode"] = wm
    if "webrtc_ip" in conn_in:
        wip = _clean_str(conn_in["webrtc_ip"])
        if wip and not _IPV4_OR_HOST_RE.fullmatch(wip):
            raise ValueError("WebRTC IP không hợp lệ")
        conn["webrtc_ip"] = wip
    if "timezone_from_ip" in conn_in:
        conn["timezone_from_ip"] = bool(conn_in["timezone_from_ip"])
    elif "geoip" in conn_in:
        conn["timezone_from_ip"] = bool(conn_in["geoip"])
    if "timezone" in conn_in:
        tz = _clean_str(conn_in["timezone"])
        if tz and not _TIMEZONE_RE.fullmatch(tz):
            raise ValueError(f"Timezone không hợp lệ: {tz}")
        conn["timezone"] = tz
    if "geo_mode" in conn_in:
        gm = _clean_str(conn_in["geo_mode"], "prompt").lower()
        if gm == "block":
            gm = "disabled"
        if gm not in VALID_GEO_MODES:
            raise ValueError(f"geo_mode không hợp lệ: {gm}")
        conn["geo_mode"] = gm
    if "geo_from_ip" in conn_in:
        conn["geo_from_ip"] = bool(conn_in["geo_from_ip"])
    if "geo_latitude" in conn_in:
        conn["geo_latitude"] = _to_optional_float(conn_in["geo_latitude"], minimum=-90.0, maximum=90.0)
    if "geo_longitude" in conn_in:
        conn["geo_longitude"] = _to_optional_float(conn_in["geo_longitude"], minimum=-180.0, maximum=180.0)

    if conn["proxy_enabled"] and (not conn["proxy_host"] or not conn["proxy_port"]):
        raise ValueError("Khi bật Proxy, cần nhập đầy đủ Host và Port")

    # Hardware section
    hw_in = raw.get("hardware") if isinstance(raw.get("hardware"), dict) else {}
    hw = base["hardware"]
    if "seed" in hw_in:
        seed_val = _to_optional_int(hw_in["seed"], minimum=1, maximum=2_147_483_647)
        hw["seed"] = seed_val if seed_val is not None else generate_seed()
    if "screen_preset" in hw_in:
        sp = _clean_str(hw_in["screen_preset"], "auto")
        if sp in SCREEN_PRESETS:
            hw["screen_preset"] = sp
            dims = SCREEN_PRESETS[sp]
            if dims is None:
                hw["screen_width"] = None
                hw["screen_height"] = None
            else:
                hw["screen_width"], hw["screen_height"] = dims
        elif sp == "custom":
            hw["screen_preset"] = "custom"
        else:
            raise ValueError(f"screen_preset không hợp lệ: {sp}")
    if "screen_width" in hw_in and hw.get("screen_preset") == "custom":
        hw["screen_width"] = _to_optional_int(hw_in["screen_width"], minimum=320, maximum=7680)
    if "screen_height" in hw_in and hw.get("screen_preset") == "custom":
        hw["screen_height"] = _to_optional_int(hw_in["screen_height"], minimum=240, maximum=4320)
    if "match_window_size" in hw_in:
        hw["match_window_size"] = bool(hw_in["match_window_size"])
    if "canvas_mode" in hw_in:
        cm = _clean_str(hw_in["canvas_mode"], "noise").lower()
        if cm not in VALID_CANVAS_MODES:
            raise ValueError(f"canvas_mode không hợp lệ: {cm}")
        hw["canvas_mode"] = cm
    if "client_rect_mode" in hw_in:
        crm = _clean_str(hw_in["client_rect_mode"], "noise").lower()
        if crm not in VALID_NOISE_REAL:
            raise ValueError(f"client_rect_mode không hợp lệ: {crm}")
        hw["client_rect_mode"] = crm
    if "webgl_image_mode" in hw_in:
        wim = _clean_str(hw_in["webgl_image_mode"], "noise").lower()
        if wim not in VALID_NOISE_REAL:
            raise ValueError(f"webgl_image_mode không hợp lệ: {wim}")
        hw["webgl_image_mode"] = wim
    if "audio_mode" in hw_in:
        am = _clean_str(hw_in["audio_mode"], "noise").lower()
        if am not in VALID_NOISE_REAL:
            raise ValueError(f"audio_mode không hợp lệ: {am}")
        hw["audio_mode"] = am
    if "audio_sample_rate" in hw_in:
        asr = _to_optional_int(hw_in["audio_sample_rate"], minimum=8000, maximum=192000)
        if asr is not None and asr not in VALID_AUDIO_RATES:
            raise ValueError(f"audio_sample_rate hỗ trợ {sorted(VALID_AUDIO_RATES)}")
        hw["audio_sample_rate"] = asr
    wmeta_raw = hw_in.get("webgl_metadata_mode", hw_in.get("webgl_mode"))
    if wmeta_raw is not None:
        wmm = _clean_str(wmeta_raw, "masked").lower()
        if wmm not in VALID_WEBGL_META_MODES:
            raise ValueError(f"webgl_metadata_mode không hợp lệ: {wmm}")
        hw["webgl_metadata_mode"] = wmm
    for key in ("webgl_vendor", "webgl_renderer", "mac_address"):
        if key in hw_in:
            hw[key] = _clean_str(hw_in[key])
    if "hardware_concurrency" in hw_in:
        hw["hardware_concurrency"] = _to_optional_int(
            hw_in["hardware_concurrency"], minimum=1, maximum=256
        )
    if "device_memory" in hw_in:
        hw["device_memory"] = _to_optional_int(hw_in["device_memory"], minimum=1, maximum=512)
    if "max_touch_points" in hw_in:
        hw["max_touch_points"] = _to_optional_int(hw_in["max_touch_points"], minimum=0, maximum=32)
    for bool_key in ("pin_cpu_cores", "bluetooth_enabled", "hide_media_devices", "allow_js_gpu_fallback"):
        if bool_key in hw_in:
            hw[bool_key] = bool(hw_in[bool_key])

    # Software section
    sw_in = raw.get("software") if isinstance(raw.get("software"), dict) else {}
    sw = base["software"]
    if "browser" in sw_in:
        br = _clean_str(sw_in["browser"], "chrome").lower()
        if br not in VALID_BROWSERS:
            raise ValueError(f"browser không hợp lệ: {br}")
        sw["browser"] = br
    if "browser_brand" in sw_in:
        brand = _clean_str(sw_in["browser_brand"], "Chrome")
        if brand not in VALID_BRANDS:
            raise ValueError(f"browser_brand không hợp lệ: {brand}")
        sw["browser_brand"] = brand
    if "browser_version" in sw_in:
        sw["browser_version"] = _clean_str(sw_in["browser_version"])[:40]
    if "search_engine" in sw_in:
        se = _clean_str(sw_in["search_engine"], "google").lower()
        if se not in VALID_SEARCH_ENGINES:
            raise ValueError(f"search_engine không hợp lệ: {se}")
        sw["search_engine"] = se
    if "os" in sw_in:
        os_val = _clean_str(sw_in["os"], "windows").lower()
        if os_val == "macos":
            os_val = "macos_intel"
        elif os_val == "macosm":
            os_val = "macos_arm"
        if os_val not in VALID_OS_CHOICES:
            raise ValueError(f"os không hợp lệ: {os_val}")
        sw["os"] = os_val
    if "custom_ua_enabled" in sw_in:
        sw["custom_ua_enabled"] = bool(sw_in["custom_ua_enabled"])
    if "user_agent" in sw_in:
        sw["user_agent"] = _clean_str(sw_in["user_agent"])
    if "font_mode" in sw_in:
        fm = _clean_str(sw_in["font_mode"], "masked").lower()
        if fm not in VALID_FONT_MODES:
            raise ValueError(f"font_mode không hợp lệ: {fm}")
        sw["font_mode"] = fm
    if "auto_locale_from_ip" in sw_in:
        sw["auto_locale_from_ip"] = bool(sw_in["auto_locale_from_ip"])
    if "locale" in sw_in:
        loc = _clean_str(sw_in["locale"])
        if loc and not _LOCALE_RE.fullmatch(loc):
            raise ValueError(f"Locale không hợp lệ: {loc}")
        sw["locale"] = loc
    if "device_name" in sw_in:
        sw["device_name"] = _clean_str(sw_in["device_name"]) or generate_device_name(sw["os"])
    if "color_scheme" in sw_in:
        cs = _clean_str(sw_in["color_scheme"]).lower()
        if cs not in VALID_COLOR_SCHEMES:
            raise ValueError(f"color_scheme không hợp lệ: {cs}")
        sw["color_scheme"] = cs
    if "timezone" in sw_in and "timezone" not in conn_in:
        tz = _clean_str(sw_in["timezone"])
        if tz and not _TIMEZONE_RE.fullmatch(tz):
            raise ValueError(f"Timezone không hợp lệ: {tz}")
        conn["timezone"] = tz

    if existing is None and sw["os"] != "windows":
        os_defaults = os_default_hardware(sw["os"])
        if "screen_preset" not in hw_in and "screen_width" not in hw_in and "screen_height" not in hw_in:
            hw["screen_preset"] = os_defaults["screen_preset"]
            hw["screen_width"] = os_defaults["screen_width"]
            hw["screen_height"] = os_defaults["screen_height"]
        if "hardware_concurrency" not in hw_in:
            hw["hardware_concurrency"] = os_defaults["hardware_concurrency"]
        if "device_memory" not in hw_in:
            hw["device_memory"] = os_defaults["device_memory"]
        if "max_touch_points" not in hw_in:
            hw["max_touch_points"] = os_defaults["max_touch_points"]
        if "device_name" not in sw_in:
            sw["device_name"] = generate_device_name(sw["os"])

    return base


def build_proxy_url(connection: dict[str, Any]) -> str | None:
    if not connection.get("proxy_enabled"):
        return None
    host = _clean_str(connection.get("proxy_host"))
    port = _clean_str(connection.get("proxy_port"))
    if not host or not port:
        return None
    scheme = _clean_str(connection.get("proxy_type"), "http").lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"

    username = _clean_str(connection.get("proxy_username"))
    password = _clean_str(connection.get("proxy_password"))
    if username:
        enc_user = quote(username, safe="")
        enc_pass = quote(password, safe="")
        auth = f"{enc_user}:{enc_pass}@" if password else f"{enc_user}@"
    else:
        auth = ""
    return f"{scheme}://{auth}{host}:{port}"


def build_proxy_dict(connection: dict[str, Any]) -> dict[str, str] | None:
    if not connection.get("proxy_enabled"):
        return None
    host = _clean_str(connection.get("proxy_host"))
    port = _clean_str(connection.get("proxy_port"))
    if not host or not port:
        return None
    scheme = _clean_str(connection.get("proxy_type"), "http").lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"

    proxy: dict[str, str] = {"server": f"{scheme}://{host}:{port}"}
    username = _clean_str(connection.get("proxy_username"))
    password = _clean_str(connection.get("proxy_password"))
    bypass = _clean_str(connection.get("proxy_bypass"))
    if username:
        proxy["username"] = username
    if password:
        proxy["password"] = password
    if bypass:
        proxy["bypass"] = bypass
    return proxy


def build_camoufox_launch_kwargs(
    profile: dict[str, Any],
    user_data_dir: str,
    *,
    fingerprint: dict[str, Any] | None = None,
    max_display: tuple[int, int] | None = None,
    resolved_geo: dict[str, Any] | None = None,
    use_webgl_config: bool = True,
) -> dict[str, Any]:
    """Translate a profile dict into kwargs for ``camoufox.sync_api.NewBrowser``."""
    quick = profile.get("quick", {})
    conn = profile.get("connection", {})
    hw = profile.get("hardware", {})
    sw = profile.get("software", {})

    config: dict[str, Any] = {}
    prefs: dict[str, Any] = {}

    os_name = normalize_os_for_engine(_clean_str(sw.get("os"), "windows"))
    proxy_dict = build_proxy_dict(conn)

    hw_seed = compute_profile_hardware_seed(hw, sw)

    # Canvas mode
    canvas_mode = hw.get("canvas_mode", "noise")
    canvas_noise: bool | None = None
    if canvas_mode == "noise":
        canvas_noise = True
    elif canvas_mode == "real":
        canvas_noise = False

    # WebGL metadata
    wmeta_mode = hw.get("webgl_metadata_mode", "masked")
    block_webgl = wmeta_mode == "block"
    webgl_config: tuple[str, str] | None = None
    if wmeta_mode == "masked" and use_webgl_config and hw.get("webgl_vendor") and hw.get("webgl_renderer"):
        webgl_config = (hw["webgl_vendor"], hw["webgl_renderer"])

    if hw.get("hardware_concurrency"):
        config["navigator.hardwareConcurrency"] = int(hw["hardware_concurrency"])
    if hw.get("max_touch_points") is not None:
        config["navigator.maxTouchPoints"] = int(hw["max_touch_points"])

    audio_mode = hw.get("audio_mode", "noise")
    if audio_mode == "noise":
        if hw.get("audio_sample_rate"):
            config["AudioContext:sampleRate"] = int(hw["audio_sample_rate"])
        config["AudioContext:outputLatency"] = round(0.01 + ((hw_seed % 90) * 0.0001), 5)

    if hw.get("hide_media_devices"):
        config["mediaDevices:enabled"] = True
        config["mediaDevices:micros"] = 0
        config["mediaDevices:webcams"] = 0
        config["mediaDevices:speakers"] = 0
        config["mediaDevices:microphoneLabels"] = []
        config["mediaDevices:microphoneGroups"] = []
        config["mediaDevices:webcamLabels"] = []
        config["mediaDevices:webcamGroups"] = []
        config["mediaDevices:speakerLabels"] = []
        config["mediaDevices:speakerGroups"] = []
        prefs["media.navigator.enabled"] = False
    else:
        dev_name = _clean_str(sw.get("device_name"), "DESKTOP-PC")
        mac_addr = _clean_str(hw.get("mac_address"), "02:00:00:00:00:01")
        mac_suffix = mac_addr.replace(":", "")[-6:].upper()
        group_hex = hashlib.sha256(f"{mac_addr}|{dev_name}".encode("utf-8")).hexdigest()
        config["mediaDevices:enabled"] = True
        config["mediaDevices:micros"] = 1
        config["mediaDevices:webcams"] = 1
        config["mediaDevices:speakers"] = 1
        config["mediaDevices:microphoneLabels"] = [f"Microphone ({dev_name} [{mac_suffix}])"]
        config["mediaDevices:microphoneGroups"] = [group_hex[:16]]
        config["mediaDevices:webcamLabels"] = [f"HD Camera ({dev_name})"]
        config["mediaDevices:webcamGroups"] = [group_hex[16:32]]
        config["mediaDevices:speakerLabels"] = [f"Speakers ({dev_name} Audio)"]
        config["mediaDevices:speakerGroups"] = [group_hex[32:48]]

    if sw.get("custom_ua_enabled") and sw.get("user_agent"):
        config["navigator.userAgent"] = sw["user_agent"]

    # Font mode
    custom_fonts_only = False
    if sw.get("font_mode") == "real":
        custom_fonts_only = True

    # Timezone
    tz_from_ip = bool(conn.get("timezone_from_ip", True))
    if not tz_from_ip and conn.get("timezone"):
        config["timezone"] = conn["timezone"]
    elif resolved_geo and resolved_geo.get("timezone"):
        config["timezone"] = resolved_geo["timezone"]

    # Locale
    locale_val: str | None = None
    auto_loc = bool(sw.get("auto_locale_from_ip", True))
    if not auto_loc and sw.get("locale"):
        locale_val = sw["locale"]
    elif resolved_geo and resolved_geo.get("locale"):
        locale_val = resolved_geo["locale"]

    # WebRTC
    webrtc_mode = conn.get("webrtc_mode", "base_on_ip")
    block_webrtc = webrtc_mode == "disabled"
    if webrtc_mode == "fixed" and conn.get("webrtc_ip"):
        wip = conn["webrtc_ip"]
        config["webrtc:ipv6" if ":" in wip else "webrtc:ipv4"] = wip
    elif webrtc_mode == "base_on_ip" and resolved_geo and resolved_geo.get("ip"):
        wip = resolved_geo["ip"]
        config["webrtc:ipv6" if ":" in wip else "webrtc:ipv4"] = wip

    # Geolocation
    geo_mode = conn.get("geo_mode", "prompt")
    if geo_mode == "disabled":
        prefs["permissions.default.geo"] = 2
    elif geo_mode == "allow":
        prefs["permissions.default.geo"] = 1
    else:
        prefs["permissions.default.geo"] = 0

    if not conn.get("geo_from_ip", True):
        if conn.get("geo_latitude") is not None and conn.get("geo_longitude") is not None:
            config["geolocation:latitude"] = float(conn["geo_latitude"])
            config["geolocation:longitude"] = float(conn["geo_longitude"])
            config["geolocation:accuracy"] = 25.0
    elif resolved_geo and resolved_geo.get("latitude") is not None:
        config["geolocation:latitude"] = float(resolved_geo["latitude"])
        config["geolocation:longitude"] = float(resolved_geo["longitude"])
        config["geolocation:accuracy"] = 50.0

    # Custom DNS over HTTPS
    doh_url = resolve_doh_url(conn.get("custom_dns", ""))
    if doh_url:
        prefs["network.trr.mode"] = 3
        prefs["network.trr.custom_uri"] = doh_url
        prefs["network.trr.uri"] = doh_url

    # Screen bounds & window size
    sw_px = hw.get("screen_width")
    sh_px = hw.get("screen_height")
    screen_obj = None
    window_tuple = None
    if sw_px and sh_px:
        w = int(sw_px)
        h = int(sh_px)
        if max_display is not None:
            w = min(w, max_display[0])
            h = min(h, max_display[1])
        try:
            from camoufox.fingerprints import Screen

            screen_obj = Screen(max_width=w, max_height=h)
        except Exception:
            screen_obj = None
        if hw.get("match_window_size", True):
            window_tuple = (w, h)

    # Enable Camoufox built-in geoip only if user wants IP-based geolocation/tz/locale and we didn't already resolve manually
    use_camoufox_geoip = bool(
        proxy_dict
        and resolved_geo is None
        and (tz_from_ip or auto_loc or conn.get("geo_from_ip", True) or webrtc_mode == "base_on_ip")
    )

    kwargs: dict[str, Any] = {
        "persistent_context": True,
        "user_data_dir": user_data_dir,
        "headless": False,
        "os": os_name,
        "humanize": bool(quick.get("humanize", False)),
        "disable_coop": bool(quick.get("disable_coop", True)),
        "block_images": bool(quick.get("block_images", False)),
        "enable_cache": bool(quick.get("enable_cache", True)),
        "block_webrtc": block_webrtc,
        "block_webgl": block_webgl,
        "pin_cpu_cores": bool(hw.get("pin_cpu_cores", False)),
        "geoip": use_camoufox_geoip,
        "i_know_what_im_doing": True,
    }
    if custom_fonts_only:
        kwargs["fonts"] = ["Arial", "Times New Roman", "Courier New", "Segoe UI"]
        kwargs["custom_fonts_only"] = True
    if canvas_noise is not None:
        kwargs["canvas_noise"] = canvas_noise
    if webgl_config is not None:
        kwargs["webgl_config"] = webgl_config
    if screen_obj is not None:
        kwargs["screen"] = screen_obj
    if window_tuple is not None:
        kwargs["window"] = window_tuple
    if fingerprint is not None:
        kwargs["fingerprint"] = fingerprint
    if proxy_dict is not None:
        kwargs["proxy"] = proxy_dict
    if locale_val:
        kwargs["locale"] = locale_val
    if sw.get("color_scheme"):
        kwargs["color_scheme"] = sw["color_scheme"]
    if config:
        kwargs["config"] = config
    if prefs:
        kwargs["firefox_user_prefs"] = prefs
    env_dict = build_profile_process_env(sw)
    if env_dict is not None:
        kwargs["env"] = env_dict

    return kwargs


def build_chromium_launch_kwargs(
    profile: dict[str, Any],
    user_data_dir: str,
    executable_path: str,
    *,
    resolved_geo: dict[str, Any] | None = None,
    proxy_override: dict[str, str] | None = None,
    remote_port: int | None = None,
    max_display: tuple[int, int] | None = None,
    chrome_version: str | None = None,
    supports_memory_flag: bool | None = None,
    window_size_override: tuple[int, int] | None = None,
    window_pos_override: tuple[int, int] | None = None,
    window_scale_override: float | None = None,
    addition_args: list[str] | None = None,
    extension_paths: list[str] | None = None,
    include_debugging_pipe: bool = True,
) -> dict[str, Any]:
    """Translate a profile dict into Playwright kwargs for adryfish/fingerprint-chromium."""
    quick = profile.get("quick", {})
    conn = profile.get("connection", {})
    hw = profile.get("hardware", {})
    sw = profile.get("software", {})

    os_choice = _clean_str(sw.get("os"), "windows")
    os_name = normalize_os_for_engine(os_choice)
    base_seed = int(hw.get("seed") or generate_seed())
    wmeta_mode = hw.get("webgl_metadata_mode", "masked")

    effective_seed = base_seed
    if wmeta_mode == "masked" and hw.get("webgl_renderer"):
        aligned = resolve_chrome_cpp_gpu_seed(
            os_name,
            hw.get("webgl_vendor", ""),
            hw.get("webgl_renderer", ""),
            base_seed,
            chrome_version=chrome_version,
        )
        if aligned is not None:
            effective_seed = aligned

    args: list[str] = [
        f"--user-data-dir={user_data_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-session-crashed-bubble",
        f"--fingerprint={effective_seed}",
        f"--fingerprint-platform={os_name}",
        f"--fingerprint-brand={sw.get('browser_brand') or 'Chrome'}",
        "--ignore-gpu-blocklist",
    ]
    if include_debugging_pipe:
        args.insert(3, "--remote-debugging-pipe")
    if os.name != "nt":
        args.insert(0, "--no-sandbox")
    if remote_port:
        args.append(f"--remote-debugging-port={int(remote_port)}")
    if hw.get("hardware_concurrency"):
        args.append(f"--fingerprint-hardware-concurrency={int(hw['hardware_concurrency'])}")
    if hw.get("device_memory") and supports_memory_flag:
        args.append(f"--fingerprint-memory={int(hw['device_memory'])}")

    disabled_spoofs: list[str] = []
    if sw.get("font_mode") == "real":
        disabled_spoofs.append("font")
    if hw.get("audio_mode") == "real":
        disabled_spoofs.append("audio")
    if hw.get("canvas_mode") == "real":
        disabled_spoofs.append("canvas")
    elif chrome_version and chrome_version.startswith("150.") and hw.get("canvas_mode") != "block":
        # Guard against Chromium 150.0.7871.186 canvas readback SIGSEGV regression
        disabled_spoofs.append("canvas")
    if hw.get("client_rect_mode") == "real":
        disabled_spoofs.append("clientrects")
    else:
        args.append("--fingerprinting-client-rects-noise")
    if wmeta_mode == "real":
        disabled_spoofs.append("gpu")
    if disabled_spoofs:
        args.append(f"--disable-spoofing={','.join(disabled_spoofs)}")

    # C++ level Canvas Block & WebGL Block
    if hw.get("canvas_mode") == "block":
        args.append("--disable-reading-from-canvas")
    if wmeta_mode == "block":
        args.extend(["--disable-webgl", "--disable-webgl2"])

    # C++ level Bluetooth toggle
    if not hw.get("bluetooth_enabled", False):
        args.append("--disable-blink-features=WebBluetooth")

    # C++ level Media Devices protection (hides or replaces real host camera & audio endpoints)
    if hw.get("hide_media_devices"):
        args.extend(
            [
                "--use-fake-device-for-media-stream=device-count=0",
                "--disable-audio-input",
                "--disable-audio-output",
            ]
        )
    else:
        args.append("--use-fake-device-for-media-stream")

    # WebRTC policy
    webrtc_mode = conn.get("webrtc_mode", "base_on_ip")
    if webrtc_mode in ("base_on_ip", "fixed", "disabled"):
        args.append("--disable-non-proxied-udp")
        args.append("--force-webrtc-ip-handling-policy=disable_non_proxied_udp")

    # Timezone & Language
    tz_val = None
    if not conn.get("timezone_from_ip", True) and conn.get("timezone"):
        tz_val = conn["timezone"]
    elif resolved_geo and resolved_geo.get("timezone"):
        tz_val = resolved_geo["timezone"]
    if tz_val:
        args.append(f"--timezone={tz_val}")

    loc_val = None
    if not sw.get("auto_locale_from_ip", True) and sw.get("locale"):
        loc_val = sw["locale"]
    elif resolved_geo and resolved_geo.get("locale"):
        loc_val = resolved_geo["locale"]
    if loc_val:
        args.append(f"--lang={loc_val}")
        args.append(f"--accept-lang={loc_val}")

    # Window size / position / scale (avoid non-maximized windows exceeding display work area)
    if window_size_override is not None:
        args.append(f"--window-size={int(window_size_override[0])},{int(window_size_override[1])}")
    else:
        sw_px = hw.get("screen_width")
        sh_px = hw.get("screen_height")
        if sw_px and sh_px and hw.get("match_window_size", True):
            win_w = int(sw_px)
            win_h = int(sh_px)
            if max_display is not None and (win_w >= max_display[0] or win_h >= max_display[1]):
                args.append("--start-maximized")
            else:
                args.append(f"--window-size={win_w},{win_h}")
        else:
            args.append("--start-maximized")

    if window_pos_override is not None:
        args.append(f"--window-position={int(window_pos_override[0])},{int(window_pos_override[1])}")
    if window_scale_override is not None and float(window_scale_override) > 0:
        args.append(f"--force-device-scale-factor={float(window_scale_override)}")

    # Custom New Tab Page: empty or chrome://newtab keeps Chromium's native default New Tab
    new_tab_raw = _clean_str(quick.get("new_tab_url"), "chrome://newtab")
    if new_tab_raw and new_tab_raw.lower() not in ("chrome://newtab", "local", "local:newtab"):
        args.append(f"--custom-ntp={new_tab_raw}")

    # Load unpacked extensions
    if extension_paths:
        valid_ext = [str(p).strip() for p in extension_paths if str(p).strip()]
        if valid_ext:
            args.append(f"--load-extension={','.join(valid_ext)}")

    # Custom DNS over HTTPS
    doh_url = resolve_doh_url(conn.get("custom_dns", ""))
    if doh_url:
        args.append("--dns-over-https-mode=secure")
        args.append(f"--dns-over-https-templates={doh_url}")

    if quick.get("block_images"):
        args.append("--blink-settings=imagesEnabled=false")

    if addition_args:
        for extra in addition_args:
            tok = str(extra).strip()
            if tok:
                args.append(tok)

    if sw.get("custom_ua_enabled") and sw.get("user_agent"):
        args.append(f"--user-agent={sw['user_agent']}")

    proxy_dict = proxy_override if proxy_override is not None else build_proxy_dict(conn)
    if proxy_dict is not None and proxy_dict.get("server"):
        args.append(f"--proxy-server={proxy_dict['server']}")
        if proxy_dict.get("bypass"):
            args.append(f"--proxy-bypass-list={proxy_dict['bypass']}")

    kwargs: dict[str, Any] = {
        "user_data_dir": user_data_dir,
        "executable_path": executable_path,
        "headless": False,
        "no_viewport": True,
        "ignore_default_args": True,
        "args": args,
    }
    if proxy_dict is not None:
        kwargs["proxy"] = proxy_dict
    if sw.get("color_scheme") in ("light", "dark"):
        kwargs["color_scheme"] = sw["color_scheme"]

    # Geolocation context option (skip CDP geolocation override on default 'prompt' unless explicitly requested)
    geo_mode = conn.get("geo_mode", "prompt")
    if geo_mode == "allow":
        kwargs["permissions"] = ["geolocation"]
    if not conn.get("geo_from_ip", True):
        if conn.get("geo_latitude") is not None and conn.get("geo_longitude") is not None:
            kwargs["geolocation"] = {
                "latitude": float(conn["geo_latitude"]),
                "longitude": float(conn["geo_longitude"]),
                "accuracy": 25.0,
            }
    elif geo_mode == "allow" and resolved_geo and resolved_geo.get("latitude") is not None:
        kwargs["geolocation"] = {
            "latitude": float(resolved_geo["latitude"]),
            "longitude": float(resolved_geo["longitude"]),
            "accuracy": 50.0,
        }
    env_dict = build_profile_process_env(sw)
    if env_dict is not None:
        kwargs["env"] = env_dict

    return kwargs
