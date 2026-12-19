"""AntiProfile Local API v1 router and shared domain operations."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qs

from .camou_compat import check_camoufox_installed
from .chromium_mgr import find_installed_chromium
from .launcher import BrowserSessionManager, send_request_via_profile
from .models import build_proxy_url
from .proxy_utils import parse_proxy_string
from .storage import (
    GatewayConfigStore,
    ProfileNotFoundError,
    ProfileStore,
    ResourceNotFoundError,
)

API_SENDER = "AntiProfile Manager v1.0"

_BROWSER_TYPE_INT = {
    1: ("chrome", "Chrome"),
    2: ("firefox", None),
    3: ("chrome", "Edge"),
    4: ("chrome", "Opera"),
    5: ("chrome", "Brave"),
}
_BROWSER_TYPE_STR = {
    "chrome": ("chrome", "Chrome"),
    "chromium": ("chrome", "Chrome"),
    "firefox": ("firefox", None),
    "camoufox": ("firefox", None),
    "edge": ("chrome", "Edge"),
    "msedge": ("chrome", "Edge"),
    "opera": ("chrome", "Opera"),
    "brave": ("chrome", "Brave"),
}

_OS_INT = {
    1: "windows",
    2: "macos_intel",
    3: "macos_arm",
    4: "linux",
    5: "android",
}
_OS_STR = {
    "windows": "windows",
    "win": "windows",
    "win32": "windows",
    "macos": "macos_intel",
    "mac": "macos_intel",
    "macos intel": "macos_intel",
    "mac_intel": "macos_intel",
    "macos_intel": "macos_intel",
    "darwin": "macos_intel",
    "macosm": "macos_arm",
    "macos_m": "macos_arm",
    "macos_arm": "macos_arm",
    "mac_apple": "macos_arm",
    "macos (apple silicon)": "macos_arm",
    "linux": "linux",
    "android": "android",
}

_WEBRTC_INT = {1: "base_on_ip", 2: "fixed", 3: "real", 4: "disabled"}
_WEBRTC_STR = {
    "baseonip": "base_on_ip",
    "base_on_ip": "base_on_ip",
    "fixed": "fixed",
    "real": "real",
    "disabled": "disabled",
}

_GEO_INT = {1: "allow", 2: "prompt", 3: "disabled"}
_GEO_STR = {"allow": "allow", "prompt": "prompt", "block": "disabled", "disabled": "disabled"}

_CANVAS_INT = {1: "noise", 2: "real", 3: "block"}
_CANVAS_STR = {"noise": "noise", "real": "real", "block": "block"}

_NOISE_REAL_INT = {1: "noise", 2: "real"}
_NOISE_REAL_STR = {"noise": "noise", "real": "real"}

_MASKED_REAL_INT = {1: "masked", 2: "real"}
_MASKED_REAL_STR = {"masked": "masked", "real": "real"}


def api_ok(data: Any = None, message: str | None = "OK") -> dict[str, Any]:
    return {
        "success": True,
        "data": data,
        "message": message,
        "sender": API_SENDER,
    }


def api_err(message: str, data: Any = None) -> dict[str, Any]:
    return {
        "success": False,
        "data": data,
        "message": str(message),
        "sender": API_SENDER,
    }


def _parse_enum(
    value: Any,
    int_map: dict[int, Any],
    str_map: dict[str, Any],
    field_name: str,
) -> Any:
    if isinstance(value, bool):
        raise ValueError(f"Giá trị {field_name} không hợp lệ: {value!r}")
    if isinstance(value, int):
        if value in int_map:
            return int_map[value]
        raise ValueError(f"Giá trị {field_name} không hợp lệ: {value!r}")
    raw = str(value).strip()
    if raw.isdigit():
        num = int(raw)
        if num in int_map:
            return int_map[num]
    key = raw.lower()
    if key in str_map:
        return str_map[key]
    raise ValueError(f"Giá trị {field_name} không hợp lệ: {value!r}")


def _parse_bool(val: Any, default: bool = False) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    s = str(val).strip().lower()
    if s in ("true", "1", "yes", "on"):
        return True
    if s in ("false", "0", "no", "off"):
        return False
    return default


def _parse_int_pair(raw: str | None, field_name: str) -> tuple[int, int] | None:
    if raw is None or not str(raw).strip():
        return None
    parts = [p.strip() for p in re.split(r"[,xX×]", str(raw).strip()) if p.strip()]
    if len(parts) != 2:
        raise ValueError(f"{field_name} phải có định dạng 'x,y', nhận được: {raw!r}")
    try:
        return int(parts[0]), int(parts[1])
    except ValueError as exc:
        raise ValueError(f"{field_name} không hợp lệ: {raw!r}") from exc


def _format_api_ts(iso_str: str | None) -> str:
    raw = str(iso_str or "").strip()
    if not raw:
        return ""
    return raw.replace("T", " ").replace("Z", "")[:19]


def serialize_api_profile(profile: dict[str, Any], store: ProfileStore) -> dict[str, Any]:
    """Serialize profile summary for Local API v1 responses (excluding fingerprint internals)."""
    sw = profile.get("software", {})
    conn = profile.get("connection", {})
    engine_browser = (sw.get("browser") or "chrome").lower()
    if engine_browser == "firefox":
        b_name = "firefox"
        cam_status = check_camoufox_installed()
        b_ver = str(sw.get("browser_version") or cam_status.get("version") or "158.0.1")
    else:
        brand = (sw.get("browser_brand") or "Chrome").lower()
        b_name = brand if brand in ("chrome", "edge", "opera", "brave") else "chrome"
        ch_info = find_installed_chromium()
        b_ver = str(sw.get("browser_version") or ch_info.get("version") or "148.0.7778.215")

    raw_os = str(sw.get("os") or "windows")
    api_os = {"macos_intel": "macos", "macos_arm": "macosm"}.get(raw_os, raw_os)

    return {
        "id": profile["id"],
        "name": profile.get("name", ""),
        "group_id": profile.get("group_id") or "",
        "storage_path": str(store.browser_data_dir(profile["id"])),
        "raw_proxy": str(build_proxy_url(conn) or ""),
        "browser": {"name": b_name, "version": b_ver},
        "os": api_os,
        "note": str(profile.get("notes") or profile.get("note") or ""),
        "pinned": bool(profile.get("pinned", False)),
        "created_at": _format_api_ts(profile.get("created_at")),
        "updated_at": _format_api_ts(profile.get("updated_at") or profile.get("created_at")),
        "tags": list(profile.get("tags") or []),
    }


def api_payload_to_internal(
    payload: dict[str, Any],
    *,
    is_create: bool,
) -> dict[str, Any]:
    """Convert flat Local API v1 create/update payload to internal nested profile patch."""
    if not isinstance(payload, dict):
        raise ValueError("Payload JSON phải là object")

    patch: dict[str, Any] = {}
    conn: dict[str, Any] = {}
    hw: dict[str, Any] = {}
    sw: dict[str, Any] = {}

    if "name" in payload and payload["name"] is not None:
        clean_name = str(payload["name"]).strip()
        if not clean_name:
            raise ValueError("name không được để trống")
        patch["name"] = clean_name
    elif is_create:
        raise ValueError("Thiếu trường bắt buộc: name")

    if "group_id" in payload and payload["group_id"] is not None:
        gid = str(payload["group_id"]).strip()
        if gid:
            patch["group_id"] = gid

    if "task_bar_title" in payload and payload["task_bar_title"] is not None:
        patch["task_bar_title"] = str(payload["task_bar_title"]).strip()

    if "note" in payload and payload["note"] is not None:
        patch["notes"] = str(payload["note"])

    if "startup_urls" in payload and payload["startup_urls"] is not None:
        lines = [ln.strip() for ln in str(payload["startup_urls"]).splitlines() if ln.strip()]
        patch["start_url"] = lines[0] if lines else ""

    if "raw_proxy" in payload and payload["raw_proxy"] is not None:
        rp = str(payload["raw_proxy"]).strip()
        if rp == "":
            conn.update(
                {
                    "proxy_enabled": False,
                    "proxy_host": "",
                    "proxy_port": "",
                    "proxy_username": "",
                    "proxy_password": "",
                }
            )
        else:
            conn.update(parse_proxy_string(rp))
            conn["proxy_enabled"] = True

    if "bypass_proxy_extensions" in payload and payload["bypass_proxy_extensions"] is not None:
        conn["static_bypass_extensions"] = str(payload["bypass_proxy_extensions"]).strip()

    if "browser_type" in payload and payload["browser_type"] is not None:
        eng_browser, brand = _parse_enum(
            payload["browser_type"], _BROWSER_TYPE_INT, _BROWSER_TYPE_STR, "browser_type"
        )
        sw["browser"] = eng_browser
        if brand is not None:
            sw["browser_brand"] = brand

    if "browser_version" in payload and payload["browser_version"] is not None:
        ver = str(payload["browser_version"]).strip()
        if ver:
            sw["browser_version"] = ver

    if "os_type" in payload and payload["os_type"] is not None:
        sw["os"] = _parse_enum(payload["os_type"], _OS_INT, _OS_STR, "os_type")

    # Omitting custom_user_agent on update resets manual UA override back to engine default
    if "custom_user_agent" in payload and payload["custom_user_agent"] is not None:
        ua = str(payload["custom_user_agent"]).strip()
        if ua:
            sw["custom_ua_enabled"] = True
            sw["user_agent"] = ua
        else:
            sw["custom_ua_enabled"] = False
            sw["user_agent"] = ""
    elif not is_create:
        sw["custom_ua_enabled"] = False

    if "webrtc_mode" in payload and payload["webrtc_mode"] is not None:
        wmode = _parse_enum(payload["webrtc_mode"], _WEBRTC_INT, _WEBRTC_STR, "webrtc_mode")
        conn["webrtc_mode"] = wmode
        if wmode == "fixed":
            fip = str(payload.get("fixed_webrtc_public_ip") or "").strip()
            if is_create and not fip:
                raise ValueError("fixed_webrtc_public_ip là bắt buộc khi webrtc_mode = 2")
            if fip:
                conn["webrtc_ip"] = fip
    if "fixed_webrtc_public_ip" in payload and payload["fixed_webrtc_public_ip"] is not None:
        conn["webrtc_ip"] = str(payload["fixed_webrtc_public_ip"]).strip()

    if "port_protect" in payload and payload["port_protect"] is not None:
        conn["block_port_scan"] = str(payload["port_protect"]).strip()

    if "geolocation_mode" in payload and payload["geolocation_mode"] is not None:
        conn["geo_mode"] = _parse_enum(
            payload["geolocation_mode"], _GEO_INT, _GEO_STR, "geolocation_mode"
        )

    if "canvas_mode" in payload and payload["canvas_mode"] is not None:
        hw["canvas_mode"] = _parse_enum(
            payload["canvas_mode"], _CANVAS_INT, _CANVAS_STR, "canvas_mode"
        )

    if "client_rect_mode" in payload and payload["client_rect_mode"] is not None:
        hw["client_rect_mode"] = _parse_enum(
            payload["client_rect_mode"], _NOISE_REAL_INT, _NOISE_REAL_STR, "client_rect_mode"
        )

    if "webgl_image_mode" in payload and payload["webgl_image_mode"] is not None:
        hw["webgl_image_mode"] = _parse_enum(
            payload["webgl_image_mode"], _NOISE_REAL_INT, _NOISE_REAL_STR, "webgl_image_mode"
        )

    if "webgl_metadata_mode" in payload and payload["webgl_metadata_mode"] is not None:
        hw["webgl_metadata_mode"] = _parse_enum(
            payload["webgl_metadata_mode"], _MASKED_REAL_INT, _MASKED_REAL_STR, "webgl_metadata_mode"
        )

    if "audio_mode" in payload and payload["audio_mode"] is not None:
        hw["audio_mode"] = _parse_enum(
            payload["audio_mode"], _NOISE_REAL_INT, _NOISE_REAL_STR, "audio_mode"
        )

    if "font_mode" in payload and payload["font_mode"] is not None:
        sw["font_mode"] = _parse_enum(
            payload["font_mode"], _MASKED_REAL_INT, _MASKED_REAL_STR, "font_mode"
        )

    if "is_masked_media" in payload and payload["is_masked_media"] is not None:
        hw["hide_media_devices"] = bool(payload["is_masked_media"])

    if "timezone_base_on_ip" in payload and payload["timezone_base_on_ip"] is not None:
        conn["timezone_from_ip"] = bool(payload["timezone_base_on_ip"])

    if "timezone" in payload and payload["timezone"] is not None:
        tz = str(payload["timezone"]).strip()
        if tz:
            conn["timezone"] = tz

    if "is_language_base_on_ip" in payload and payload["is_language_base_on_ip"] is not None:
        sw["auto_locale_from_ip"] = bool(payload["is_language_base_on_ip"])

    if "fixed_language" in payload and payload["fixed_language"] is not None:
        lang = str(payload["fixed_language"]).strip()
        if lang:
            sw["locale"] = lang

    if conn:
        patch["connection"] = conn
    if hw:
        patch["hardware"] = hw
    if sw:
        patch["software"] = sw
    return patch


# ---------------------------------------------------------------------------
# Shared domain operations (called by both HTTP v1 endpoints and MCP tools)
# ---------------------------------------------------------------------------


def op_list_profiles(
    store: ProfileStore,
    *,
    page: int = 1,
    page_size: int = 30,
    search: str = "",
    sort: int = 0,
) -> dict[str, Any]:
    res = store.list_profiles_paginated(page=page, page_size=page_size, search=search, sort=sort)
    res["data"] = [serialize_api_profile(p, store) for p in res["data"]]
    return res


def op_get_profile(store: ProfileStore, profile_id: str) -> dict[str, Any]:
    try:
        prof = store.get_profile(profile_id)
    except ProfileNotFoundError as exc:
        raise ProfileNotFoundError("Invalid profile id") from exc
    return serialize_api_profile(prof, store)


def op_create_profile(store: ProfileStore, payload: dict[str, Any]) -> dict[str, Any]:
    internal_patch = api_payload_to_internal(payload, is_create=True)
    created = store.create_profile(internal_patch)
    return serialize_api_profile(created, store)


def op_update_profile(
    store: ProfileStore,
    profile_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    try:
        store.get_profile(profile_id)
    except ProfileNotFoundError as exc:
        raise ProfileNotFoundError("Invalid profile id") from exc
    internal_patch = api_payload_to_internal(payload, is_create=False)
    updated = store.update_profile(profile_id, internal_patch)
    return serialize_api_profile(updated, store)


def op_delete_profile(
    store: ProfileStore,
    sessions: BrowserSessionManager,
    profile_id: str,
    *,
    mode: str = "soft",
) -> None:
    try:
        store.get_profile(profile_id, include_deleted=(mode == "hard"))
    except ProfileNotFoundError as exc:
        raise ProfileNotFoundError("Invalid profile id") from exc
    clean_mode = (mode or "soft").strip().lower()
    if clean_mode not in ("soft", "hard"):
        raise ValueError("mode phải là 'soft' hoặc 'hard'")
    if sessions.is_running(profile_id):
        sessions.stop_profile(profile_id)
    store.delete_profile(
        profile_id,
        soft=(clean_mode == "soft"),
        delete_data=(clean_mode == "hard"),
    )


def op_start_profile(
    store: ProfileStore,
    sessions: BrowserSessionManager,
    gateway_store: GatewayConfigStore,
    profile_id: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        prof = store.get_profile(profile_id)
    except ProfileNotFoundError as exc:
        raise ProfileNotFoundError("Invalid profile id") from exc

    q = params or {}
    rport = q.get("remote_debugging_port")
    if rport is None or str(rport).strip() == "":
        browser_eng = (prof.get("software", {}).get("browser") or "chrome").lower()
        remote_port = 0 if browser_eng == "chrome" else None
    else:
        remote_port = int(rport)

    win_size = _parse_int_pair(q.get("window_size"), "window_size")
    win_pos = _parse_int_pair(q.get("window_pos"), "window_pos")
    win_scale_raw = q.get("window_scale")
    win_scale = float(win_scale_raw) if win_scale_raw not in (None, "") else None
    skip_proxy_check = _parse_bool(q.get("skip_proxy_check"), default=False)
    addition_args = str(q.get("addition_args") or "").strip() or None
    gw_cfg = gateway_store.load()

    info = sessions.launch_profile(
        profile_id,
        replace_active=False,
        remote_port=remote_port,
        window_size=win_size,
        window_pos=win_pos,
        window_scale=win_scale,
        addition_args=addition_args,
        skip_proxy_check=skip_proxy_check,
        default_launch_args=str(gw_cfg.get("default_launch_args") or ""),
    )

    return {
        "profile_id": profile_id,
        "driver_path": info.get("driver_path") or "",
        "remote_debugging_port": info.get("remote_port"),
        "websocket_debugging_url": info.get("websocket_debugging_url"),
        "addition_info": {
            "process_id": int(info.get("process_id") or 0),
            "profile_name": str(prof.get("name") or ""),
            "window_handle": int(info.get("window_handle") or 0),
            "exec_time": int(info.get("exec_time_ms") or 0),
        },
    }


def op_stop_profile(
    store: ProfileStore,
    sessions: BrowserSessionManager,
    profile_id: str,
) -> None:
    try:
        store.get_profile(profile_id)
    except ProfileNotFoundError as exc:
        raise ProfileNotFoundError("Invalid profile id") from exc
    sessions.stop_profile(profile_id)


def op_pin_profile(
    store: ProfileStore,
    profile_id: str,
    *,
    state: bool = True,
) -> dict[str, Any]:
    try:
        store.get_profile(profile_id)
    except ProfileNotFoundError as exc:
        raise ProfileNotFoundError("Invalid profile id") from exc
    updated = store.update_profile(profile_id, {"pinned": bool(state)})
    return serialize_api_profile(updated, store)


def op_request_profile(
    store: ProfileStore,
    sessions: BrowserSessionManager,
    profile_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    try:
        store.get_profile(profile_id)
    except ProfileNotFoundError as exc:
        raise ProfileNotFoundError("Invalid profile id") from exc
    if not isinstance(payload, dict):
        raise ValueError("Payload JSON phải là object")
    return send_request_via_profile(
        store,
        sessions,
        profile_id,
        url=str(payload.get("url") or ""),
        method=str(payload.get("method") or "GET"),
        headers=payload.get("headers"),
        body=payload.get("body"),
        include_cookies=_parse_bool(payload.get("include_cookies"), default=True),
        timeout_seconds=float(payload.get("timeout_seconds") or 30.0),
    )


def op_browser_versions() -> dict[str, list[str]]:
    ch_info = find_installed_chromium()
    chromium_versions: list[str] = []
    if ch_info.get("version"):
        chromium_versions.append(str(ch_info["version"]))
    for known in ("148.0.7778.215", "150.0.7871.186"):
        if known not in chromium_versions:
            chromium_versions.append(known)

    cam_info = check_camoufox_installed()
    firefox_versions: list[str] = []
    if cam_info.get("version"):
        firefox_versions.append(str(cam_info["version"]))
    if "158.0.1-beta.41" not in firefox_versions:
        firefox_versions.append("158.0.1-beta.41")

    return {"chromium": chromium_versions, "firefox": firefox_versions}


# ---------------------------------------------------------------------------
# HTTP /api/v1 router
# ---------------------------------------------------------------------------


def _q1(query: dict[str, list[str]], key: str, default: str | None = None) -> str | None:
    vals = query.get(key)
    return vals[0] if vals else default


def _q_int(query: dict[str, list[str]], key: str, default: int) -> int:
    val = _q1(query, key)
    if val is None or val == "":
        return default
    try:
        return int(val)
    except ValueError:
        return default


def handle_local_api_v1_request(
    method: str,
    path: str,
    raw_query: str,
    body_bytes: bytes,
    *,
    store: ProfileStore,
    sessions: BrowserSessionManager,
    gateway_store: GatewayConfigStore,
) -> tuple[int, dict[str, Any]] | None:
    """Dispatch `/api/v1*` endpoints. Returns `(status_code, json_body)` or `None`."""
    if path == "/api/v1" or path == "/api/v1/":
        return 200, api_ok("AntiProfile Local API", message=None)

    if not path.startswith("/api/v1/"):
        return None

    sub = path[len("/api/v1") :]
    query = parse_qs(raw_query or "", keep_blank_values=True)

    payload: dict[str, Any] = {}
    if method == "POST":
        if body_bytes:
            try:
                parsed = json.loads(body_bytes.decode("utf-8"))
                if isinstance(parsed, dict):
                    payload = parsed
                else:
                    return 200, api_err("Invalid JSON body")
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                return 200, api_err(f"Invalid JSON: {exc}")

    try:
        # ---- Browsers ----
        if method == "GET" and sub == "/browsers/versions":
            return 200, api_ok(op_browser_versions())

        # ---- Profiles ----
        if method == "GET" and sub == "/profiles":
            return 200, api_ok(
                op_list_profiles(
                    store,
                    page=_q_int(query, "page", 1),
                    page_size=_q_int(query, "page_size", 30),
                    search=_q1(query, "search", "") or "",
                    sort=_q_int(query, "sort", 0),
                )
            )

        if method == "POST" and sub == "/profiles/create":
            return 200, api_ok(op_create_profile(store, payload))

        if method == "POST" and sub.startswith("/profiles/update/"):
            pid = sub[len("/profiles/update/") :].strip("/")
            return 200, api_ok(op_update_profile(store, pid, payload))

        if method == "GET" and sub.startswith("/profiles/delete/"):
            pid = sub[len("/profiles/delete/") :].strip("/")
            mode = _q1(query, "mode", "soft") or "soft"
            op_delete_profile(store, sessions, pid, mode=mode)
            return 200, api_ok(None)

        if method == "GET" and sub.startswith("/profiles/start/"):
            pid = sub[len("/profiles/start/") :].strip("/")
            flat_q = {k: v[0] for k, v in query.items() if v}
            return 200, api_ok(op_start_profile(store, sessions, gateway_store, pid, flat_q))

        if method == "GET" and sub.startswith("/profiles/stop/"):
            pid = sub[len("/profiles/stop/") :].strip("/")
            op_stop_profile(store, sessions, pid)
            return 200, api_ok(None)

        if method == "GET" and sub.startswith("/profiles/pin/"):
            pid = sub[len("/profiles/pin/") :].strip("/")
            state = _parse_bool(_q1(query, "state", "true"), default=True)
            return 200, api_ok(op_pin_profile(store, pid, state=state))

        if method == "POST" and sub.startswith("/profiles/request/"):
            pid = sub[len("/profiles/request/") :].strip("/")
            return 200, api_ok(op_request_profile(store, sessions, pid, payload))

        if method == "GET" and sub.startswith("/profiles/"):
            pid = sub[len("/profiles/") :].strip("/")
            if pid and "/" not in pid:
                return 200, api_ok(op_get_profile(store, pid))

        # ---- Groups ----
        if method == "GET" and sub == "/groups":
            return 200, api_ok(
                store.list_groups_paginated(
                    page=_q_int(query, "page", 1),
                    page_size=_q_int(query, "page_size", 30),
                    search=_q1(query, "search", "") or "",
                    sort=_q_int(query, "sort", 0),
                )
            )

        if method == "POST" and sub == "/groups/create":
            return 200, api_ok(
                store.create_group(
                    str(payload.get("name") or ""),
                    sort_order=int(payload.get("sort_order") or 0),
                )
            )

        if method == "POST" and sub.startswith("/groups/update/"):
            gid = sub[len("/groups/update/") :].strip("/")
            so = payload.get("sort_order")
            return 200, api_ok(
                store.update_group(
                    gid,
                    str(payload.get("name") or ""),
                    sort_order=int(so) if so is not None else None,
                )
            )

        if method == "GET" and sub.startswith("/groups/delete/"):
            gid = sub[len("/groups/delete/") :].strip("/")
            store.delete_group(gid)
            return 200, api_ok(None)

        if method == "GET" and sub.startswith("/groups/"):
            gid = sub[len("/groups/") :].strip("/")
            if gid and "/" not in gid:
                return 200, api_ok(store.get_group(gid))

        # ---- Proxies ----
        if method == "GET" and sub == "/proxies":
            return 200, api_ok(
                store.list_proxies_paginated(
                    page=_q_int(query, "page", 1),
                    page_size=_q_int(query, "page_size", 30),
                    search=_q1(query, "search", "") or "",
                    sort=_q_int(query, "sort", 0),
                )
            )

        if method == "POST" and sub == "/proxies/create":
            return 200, api_ok(
                store.create_proxy(
                    str(payload.get("raw_proxy") or ""),
                    meta_data=payload.get("meta_data"),
                )
            )

        if method == "POST" and sub.startswith("/proxies/update/"):
            pxid = sub[len("/proxies/update/") :].strip("/")
            return 200, api_ok(store.update_proxy(pxid, str(payload.get("raw_proxy") or "")))

        if method == "GET" and sub.startswith("/proxies/delete/"):
            pxid = sub[len("/proxies/delete/") :].strip("/")
            store.delete_proxy(pxid)
            return 200, api_ok(None)

        if method == "GET" and sub.startswith("/proxies/"):
            pxid = sub[len("/proxies/") :].strip("/")
            if pxid and "/" not in pxid:
                return 200, api_ok(store.get_proxy(pxid))

        # ---- Extensions ----
        if method == "GET" and sub == "/extensions":
            exts = [
                {
                    "id": e["id"],
                    "name": e.get("name", ""),
                    "version": e.get("version", ""),
                    "is_active": bool(e.get("is_active", False)),
                    "applied_group_ids": list(e.get("applied_group_ids") or []),
                }
                for e in store.list_extensions()
            ]
            return 200, api_ok(exts)

        if method == "GET" and sub.startswith("/extensions/update-state/"):
            ext_id = sub[len("/extensions/update-state/") :].strip("/")
            if "active" not in query:
                return 200, api_err("Missing required query param: active")
            active = _parse_bool(_q1(query, "active"), default=True)
            grp_raw = _q1(query, "applied_group_ids")
            group_ids = (
                [g.strip() for g in grp_raw.split(",") if g.strip()]
                if grp_raw is not None
                else None
            )
            store.update_extension_state(ext_id, active=active, applied_group_ids=group_ids)
            return 200, api_ok(None, message="Extension state updated successfully")

    except (ProfileNotFoundError, ResourceNotFoundError, ValueError, RuntimeError) as exc:
        return 200, api_err(str(exc))
    except Exception as exc:
        return 200, api_err(f"Internal error: {exc}")

    return 404, api_err("Endpoint not found")
