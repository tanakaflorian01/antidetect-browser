"""Dual-engine (Camoufox + Fingerprint-Chromium) manager and session runner."""

from __future__ import annotations

import asyncio
import concurrent.futures
import ctypes
import hashlib
import json
import logging
import os
import queue
import re
import shlex
import socket
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from .camou_compat import (
    apply_fpgen_py315_patch,
    check_camoufox_installed,
    is_chrome_cpp_gpu,
    is_native_camoufox_gpu,
    list_available_gpus,
)
from .chromium_mgr import download_latest_chromium, find_installed_chromium
from .cookies import parse_cookies_input
from .diagnostics import (
    COLLECT_BROWSER_TELEMETRY_JS,
    TLS_PROBE_URLS,
    evaluate_diagnostics_report,
    evaluate_native_chrome_diagnostics,
    parse_tls_probe_response,
)
from .models import (
    build_camoufox_launch_kwargs,
    build_chromium_launch_kwargs,
    build_proxy_url,
    compute_profile_hardware_seed,
    normalize_os_for_engine,
    utc_now_iso,
)
from .proxy_relay import LocalSocks5HttpRelay
from .storage import ProfileStore

logger = logging.getLogger("cloak_manager")


class EngineManager:
    """Manages keyless Camoufox (Firefox) and Fingerprint-Chromium (Chrome) engines."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._downloading: dict[str, bool] = {"firefox": False, "chrome": False}
        self._download_errors: dict[str, str | None] = {"firefox": None, "chrome": None}

    def get_status(self) -> dict[str, Any]:
        from importlib.metadata import PackageNotFoundError, version as pkg_version

        try:
            import camoufox  # noqa: F401
            from camoufox.pkgman import OS_NAME

            camou_pkg_ok = True
            try:
                camou_ver = pkg_version("camoufox")
            except PackageNotFoundError:
                camou_ver = "unknown"
            platform_tag = OS_NAME
        except ImportError:
            camou_pkg_ok = False
            camou_ver = None
            platform_tag = "unknown"

        ff_bin = check_camoufox_installed() if camou_pkg_ok else {"installed": False, "version": None, "path": None}
        ch_bin = find_installed_chromium()

        return {
            "package_installed": camou_pkg_ok,
            "keyless": True,
            "wrapper_version": camou_ver,
            "platform": platform_tag,
            "engines": {
                "chrome": {
                    **ch_bin,
                    "downloading": self._downloading["chrome"],
                    "download_error": self._download_errors["chrome"],
                },
                "firefox": {
                    **ff_bin,
                    "downloading": self._downloading["firefox"],
                    "download_error": self._download_errors["firefox"],
                },
            },
            # Legacy top-level alias for compatibility
            "binary": {
                **ff_bin,
                "downloading": self._downloading["firefox"] or self._downloading["chrome"],
                "download_error": self._download_errors["firefox"] or self._download_errors["chrome"],
            },
        }

    def get_gpus(self, os_name: str = "windows") -> list[dict[str, str]]:
        raw = (os_name or "windows").strip().lower()
        key = raw if raw in ("windows", "macos", "macos_arm", "macos_intel", "linux") else normalize_os_for_engine(raw)
        return list_available_gpus(key)

    def start_binary_download(self, target: str = "chrome") -> dict[str, Any]:
        engine = "firefox" if target == "firefox" else "chrome"
        with self._lock:
            if self._downloading[engine]:
                return {"started": False, "engine": engine, "downloading": True}
            self._downloading[engine] = True
            self._download_errors[engine] = None

        def _worker() -> None:
            try:
                if engine == "firefox":
                    from camoufox.fpgen_model import ensure_fpgen_model
                    from camoufox.pkgman import CamoufoxFetcher

                    CamoufoxFetcher().install()
                    ensure_fpgen_model()
                else:
                    download_latest_chromium()
            except Exception as exc:
                self._download_errors[engine] = str(exc)
            finally:
                with self._lock:
                    self._downloading[engine] = False

        threading.Thread(target=_worker, name=f"download-{engine}", daemon=True).start()
        return {"started": True, "engine": engine, "downloading": True}


@dataclass
class _Command:
    action: str
    payload: Any = None
    future: concurrent.futures.Future = field(default_factory=concurrent.futures.Future)


def _get_max_display() -> tuple[int, int] | None:
    if os.name == "nt":
        try:
            from ctypes import wintypes

            rect = wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                w = int(rect.right - rect.left)
                h = int(rect.bottom - rect.top)
                if w > 0 and h > 0:
                    return (w, h)
        except Exception:
            pass
    try:
        from camoufox.display import largest_display

        disp = largest_display()
        if disp is not None:
            return (int(disp.width), int(disp.height))
    except Exception:
        pass
    return None


def _find_windows_for_pid(pid: int) -> list[int]:
    if os.name != "nt" or not pid:
        return []
    hwnds: list[int] = []
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            win_pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
            if int(win_pid.value) == int(pid):
                hwnds.append(int(hwnd))
            return True

        user32.EnumWindows(enum_proc_t(_cb), 0)
    except Exception:
        return []
    return hwnds


def _focus_hwnd(hwnd: int) -> bool:
    if os.name != "nt" or not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        user32.ShowWindow(int(hwnd), 9)  # SW_RESTORE
        user32.SetForegroundWindow(int(hwnd))
        return True
    except Exception:
        return False


def _close_hwnds_gracefully(hwnds: list[int]) -> None:
    if os.name != "nt" or not hwnds:
        return
    try:
        user32 = ctypes.windll.user32
        for hwnd in hwnds:
            try:
                user32.PostMessageW(int(hwnd), 0x0010, 0, 0)  # WM_CLOSE
            except Exception:
                pass
    except Exception:
        pass


def _get_hwnd_geometry(
    hwnd: int,
) -> tuple[tuple[int, int, int, int] | None, tuple[int, int, int, int] | None]:
    if os.name != "nt" or not hwnd:
        return (None, None)
    try:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        wr = wintypes.RECT()
        cr = wintypes.RECT()
        ok_w = bool(user32.GetWindowRect(int(hwnd), ctypes.byref(wr)))
        ok_c = bool(user32.GetClientRect(int(hwnd), ctypes.byref(cr)))
        win_rect = (int(wr.left), int(wr.top), int(wr.right), int(wr.bottom)) if ok_w else None
        cli_rect = (int(cr.left), int(cr.top), int(cr.right), int(cr.bottom)) if ok_c else None
        return (win_rect, cli_rect)
    except Exception:
        return (None, None)


def _resolve_proxy_geo(proxy_url: str) -> dict[str, Any] | None:
    """Resolve exit IP, timezone, locale, and lat/lon via GeoIP AIO database."""
    try:
        from camoufox.geolocation import get_geolocation
        from camoufox.ip import public_ip

        exit_ip = public_ip(proxy_url)
        geo = get_geolocation(exit_ip)
        cfg = geo.as_config()
        lang = cfg.get("locale:language", "en")
        region = cfg.get("locale:region", "US")
        locale = f"{lang}-{region}" if region else lang
        return {
            "ip": exit_ip,
            "timezone": cfg.get("timezone"),
            "locale": locale,
            "latitude": cfg.get("geolocation:latitude"),
            "longitude": cfg.get("geolocation:longitude"),
        }
    except Exception as exc:
        logger.debug("GeoIP resolution fallback failed: %s", exc)
        return None


def _build_optional_init_script(
    profile: dict[str, Any],
    browser_type: str,
    *,
    apply_webgl_js: bool = False,
    apply_memory_js: bool = False,
) -> str:
    """Return deterministic JS hooks only where engine C++ lacks a native hook."""
    hw = profile.get("hardware", {})
    sw = profile.get("software", {})
    hw_seed = compute_profile_hardware_seed(hw, sw)
    allow_js_fallback = bool(hw.get("allow_js_gpu_fallback", False))
    parts: list[str] = []

    if apply_memory_js and browser_type == "chrome" and hw.get("device_memory"):
        parts.append(
            f"""
            (() => {{
              try {{
                Object.defineProperty(Navigator.prototype, 'deviceMemory', {{
                  get: () => {int(hw['device_memory'])},
                  configurable: true
                }});
              }} catch (e) {{}}
            }})();
            """
        )

    if browser_type == "firefox" and hw.get("canvas_mode") == "block":
        parts.append(
            """
            (() => {
              HTMLCanvasElement.prototype.toDataURL = function() { return 'data:,'; };
              const origGetImg = CanvasRenderingContext2D.prototype.getImageData;
              CanvasRenderingContext2D.prototype.getImageData = function(x, y, w, h) {
                const img = origGetImg.call(this, x, y, w, h);
                img.data.fill(0);
                return img;
              };
            })();
            """
        )

    if apply_webgl_js and hw.get("webgl_metadata_mode", "masked") == "masked" and (
        hw.get("webgl_vendor") or hw.get("webgl_renderer")
    ):
        vendor_js = json.dumps(hw.get("webgl_vendor") or "")
        renderer_js = json.dumps(hw.get("webgl_renderer") or "")
        parts.append(
            f"""
            (() => {{
              try {{
                const v = {vendor_js};
                const r = {renderer_js};
                const patchProto = (proto) => {{
                  if (!proto || !proto.getParameter) return;
                  const orig = proto.getParameter;
                  proto.getParameter = function(param) {{
                    if (param === 37445 && v) return v;
                    if (param === 37446 && r) return r;
                    return orig.call(this, param);
                  }};
                }};
                if (typeof WebGLRenderingContext !== 'undefined') patchProto(WebGLRenderingContext.prototype);
                if (typeof WebGL2RenderingContext !== 'undefined') patchProto(WebGL2RenderingContext.prototype);
              }} catch (e) {{}}
            }})();
            """
        )

    # WebGL image readPixels() noise: Pure C++ Chrome keeps zero add_init_script by default
    # (preserving [native code] prototypes like CloakBrowser); JS hook runs on Firefox or opt-in fallback.
    if (
        (browser_type == "firefox" or allow_js_fallback)
        and hw.get("webgl_image_mode", "noise") == "noise"
        and hw.get("webgl_metadata_mode", "masked") != "block"
    ):
        parts.append(
            """
            (() => {
              try {
                const BASE_SEED = __HW_SEED__ >>> 0;
                const maskFn = (fn, orig) => {
                  try {
                    Object.defineProperty(fn, 'name', { value: orig.name, configurable: true });
                    Object.defineProperty(fn, 'length', { value: orig.length, configurable: true });
                  } catch (_) {}
                  return fn;
                };
                const patchReadPixels = (proto) => {
                  if (!proto || !proto.readPixels) return;
                  const orig = proto.readPixels;
                  const wrapped = function(x, y, width, height, format, type, pixels, dstOffset) {
                    const ret = orig.apply(this, arguments);
                    try {
                      if (!pixels || typeof pixels === 'number' || !ArrayBuffer.isView(pixels)) return ret;
                      const off = Number(dstOffset) || 0;
                      const avail = pixels.length - off;
                      if (avail < 4) return ret;
                      const totalPixels = Math.floor(avail / 4);
                      let state = (BASE_SEED ^ (Math.imul(width | 0, 73856093)) ^ (Math.imul(height | 0, 19349663))) >>> 0;
                      const nextRand = () => {
                        state = (state + 0x6D2B79F5) >>> 0;
                        let t = Math.imul(state ^ (state >>> 15), 1 | state);
                        t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
                        return (t ^ (t >>> 14)) >>> 0;
                      };
                      const count = Math.min(16, totalPixels);
                      const seen = new Set();
                      const isFloat = pixels instanceof Float32Array;
                      for (let i = 0; i < count * 2 && seen.size < count; i++) {
                        const px = nextRand() % totalPixels;
                        const ch = nextRand() % 3; // R, G, or B (keep alpha unchanged)
                        const idx = off + px * 4 + ch;
                        if (idx >= pixels.length || seen.has(idx)) continue;
                        seen.add(idx);
                        if (isFloat) {
                          pixels[idx] = pixels[idx] + ((nextRand() & 1) ? 0.0002 : -0.0002);
                        } else {
                          pixels[idx] = pixels[idx] ^ 1;
                        }
                      }
                    } catch (_) {}
                    return ret;
                  };
                  proto.readPixels = maskFn(wrapped, orig);
                };
                if (typeof WebGLRenderingContext !== 'undefined') patchReadPixels(WebGLRenderingContext.prototype);
                if (typeof WebGL2RenderingContext !== 'undefined') patchReadPixels(WebGL2RenderingContext.prototype);
              } catch (e) {}
            })();
            """.replace("__HW_SEED__", str(hw_seed))
        )

    # Firefox ClientRects deterministic noise (Camoufox 158 has no C++ clientRects property)
    if browser_type == "firefox" and hw.get("client_rect_mode", "noise") == "noise":
        parts.append(
            """
            (() => {
              try {
                const s = __HW_SEED__ >>> 0;
                const offsetFrom = (shift) => {
                  const v = (((s >>> shift) & 0xff) / 255 - 0.5) * 0.0008;
                  return Math.abs(v) < 0.00005 ? (v >= 0 ? 0.00011 : -0.00011) : v;
                };
                const dx = offsetFrom(0);
                const dy = offsetFrom(8);
                const dw = offsetFrom(16);
                const dh = offsetFrom(24);
                const shiftRect = (r) => {
                  if (!r || (r.width === 0 && r.height === 0)) return r;
                  const nx = r.x ? r.x + dx : r.x;
                  const ny = r.y ? r.y + dy : r.y;
                  const nw = r.width ? r.width + dw : r.width;
                  const nh = r.height ? r.height + dh : r.height;
                  return typeof DOMRect !== 'undefined' && DOMRect.fromRect
                    ? DOMRect.fromRect({ x: nx, y: ny, width: nw, height: nh })
                    : r;
                };
                for (const Proto of [typeof Element !== 'undefined' ? Element.prototype : null, typeof Range !== 'undefined' ? Range.prototype : null]) {
                  if (!Proto) continue;
                  if (Proto.getBoundingClientRect) {
                    const origB = Proto.getBoundingClientRect;
                    Proto.getBoundingClientRect = function() {
                      return shiftRect(origB.call(this));
                    };
                  }
                  if (Proto.getClientRects) {
                    const origL = Proto.getClientRects;
                    Proto.getClientRects = function() {
                      const list = origL.call(this);
                      const out = [];
                      for (let i = 0; i < list.length; i++) out.push(shiftRect(list[i]));
                      out.item = (idx) => out[idx] || null;
                      return out;
                    };
                  }
                }
              } catch (e) {}
            })();
            """.replace("__HW_SEED__", str(hw_seed))
        )

    # AudioContext deterministic buffer noise: Pure C++ Chrome uses native C++ sampleRate offsets
    # by default (preserving [native code]); JS buffer noise runs on Firefox or opt-in fallback.
    if (browser_type == "firefox" or allow_js_fallback) and hw.get("audio_mode", "noise") == "noise":
        parts.append(
            """
            (() => {
              try {
                if (typeof AudioBuffer === 'undefined' || !AudioBuffer.prototype.getChannelData) return;
                const SEED = __HW_SEED__ >>> 0;
                const patchedChannels = new WeakSet();
                const origGetChannelData = AudioBuffer.prototype.getChannelData;
                AudioBuffer.prototype.getChannelData = function(channel) {
                  const arr = origGetChannelData.call(this, channel);
                  try {
                    if (arr && arr.length > 0 && !patchedChannels.has(arr)) {
                      patchedChannels.add(arr);
                      let st = (SEED ^ Math.imul((channel | 0) + 1, 2654435761) ^ arr.length) >>> 0;
                      const step = Math.max(1, Math.floor(arr.length / 64));
                      for (let i = 0; i < arr.length; i += step) {
                        st = (Math.imul(st, 1664525) + 1013904223) >>> 0;
                        if (Math.abs(arr[i]) > 1e-9 || i % (step * 3) === 0) {
                          arr[i] += (((st & 0xffff) / 65535) - 0.5) * 1e-6;
                        }
                      }
                    }
                  } catch (_) {}
                  return arr;
                };
                if (AudioBuffer.prototype.copyFromChannel) {
                  AudioBuffer.prototype.copyFromChannel = function(dest, channelNumber, startInChannel = 0) {
                    const src = this.getChannelData(channelNumber);
                    const start = Math.max(0, startInChannel | 0);
                    const count = Math.min(dest.length, Math.max(0, src.length - start));
                    if (count > 0) dest.set(src.subarray(start, start + count), 0);
                  };
                }
              } catch (e) {}
            })();
            """.replace("__HW_SEED__", str(hw_seed))
        )

    # Chrome fake MediaDevices JS labels/IDs only when JS fallback is explicitly enabled;
    # Pure C++ mode relies on --use-fake-device-for-media-stream natively with [native code].
    if browser_type == "chrome" and allow_js_fallback and not hw.get("hide_media_devices"):
        dev_name = str(sw.get("device_name") or "DESKTOP-PC").strip() or "DESKTOP-PC"
        mac_addr = str(hw.get("mac_address") or "02:00:00:00:00:01").strip().upper()
        mac_short = mac_addr.replace(":", "")[-6:]
        id_digest = hashlib.sha256(f"{hw_seed}|{mac_addr}|{dev_name}".encode("utf-8")).hexdigest()
        devices_payload = json.dumps(
            [
                {
                    "deviceId": id_digest[:64],
                    "groupId": hashlib.sha256((id_digest + "mic").encode()).hexdigest()[:64],
                    "kind": "audioinput",
                    "label": f"Microphone ({dev_name} [{mac_short}])",
                },
                {
                    "deviceId": hashlib.sha256((id_digest + "cam").encode()).hexdigest()[:64],
                    "groupId": hashlib.sha256((id_digest + "camgrp").encode()).hexdigest()[:64],
                    "kind": "videoinput",
                    "label": f"HD Camera ({dev_name})",
                },
                {
                    "deviceId": hashlib.sha256((id_digest + "spk").encode()).hexdigest()[:64],
                    "groupId": hashlib.sha256((id_digest + "spkgrp").encode()).hexdigest()[:64],
                    "kind": "audiooutput",
                    "label": f"Speakers ({dev_name} Audio)",
                },
            ]
        )
        parts.append(
            """
            (() => {
              try {
                if (typeof MediaDevices === 'undefined' || !MediaDevices.prototype.enumerateDevices) return;
                const FAKE_LIST = __DEVICES_JSON__;
                const origEnum = MediaDevices.prototype.enumerateDevices;
                const wrapped = async function() {
                  return FAKE_LIST.map((d) => {
                    const obj = typeof MediaDeviceInfo !== 'undefined' ? Object.create(MediaDeviceInfo.prototype) : {};
                    Object.defineProperties(obj, {
                      deviceId: { value: d.deviceId, enumerable: true },
                      groupId: { value: d.groupId, enumerable: true },
                      kind: { value: d.kind, enumerable: true },
                      label: { value: d.label, enumerable: true },
                    });
                    obj.toJSON = () => ({ deviceId: d.deviceId, groupId: d.groupId, kind: d.kind, label: d.label });
                    return obj;
                  });
                };
                try {
                  Object.defineProperty(wrapped, 'name', { value: origEnum.name, configurable: true });
                  Object.defineProperty(wrapped, 'length', { value: origEnum.length, configurable: true });
                } catch (_) {}
                MediaDevices.prototype.enumerateDevices = wrapped;
              } catch (e) {}
            })();
            """.replace("__DEVICES_JSON__", devices_payload)
        )

    combined = "\n".join(parts).strip()
    if not combined:
        return ""
    if browser_type == "firefox":
        # Playwright Firefox add_init_script executes in an Xray sandbox; evaluate inside the
        # page's unwrapped JS compartment so TypedArrays and DOMRects avoid Xray barriers.
        payload_js = json.dumps(combined)
        return (
            "(() => {\n"
            f"  const __code = {payload_js};\n"
            "  try {\n"
            "    if (window.wrappedJSObject && typeof window.wrappedJSObject.eval === 'function') {\n"
            "      window.wrappedJSObject.eval(__code);\n"
            "      return;\n"
            "    }\n"
            "  } catch (_) {}\n"
            "  try { window.eval(__code); } catch (_) {}\n"
            "})();"
        )
    return combined


def _install_port_scan_blocker(context: Any, spec: str) -> None:
    """Abort localhost/127.0.0.1 port-scan requests matching user's blocked ports."""
    tokens = [t.strip() for t in re.split(r"[;,\s]+", spec or "") if t.strip()]
    if not tokens:
        return
    block_all_local = "127.0.0.1" in tokens or "localhost" in tokens
    blocked_ports = {t for t in tokens if t.isdigit()}
    if not block_all_local and not blocked_ports:
        return

    local_re = re.compile(r"^(?:https?|wss?)://(?:localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0)(?::(\d+))?(?:/|$)", re.I)

    def _handler(route: Any) -> None:
        url = route.request.url
        m = local_re.match(url)
        if not m:
            route.continue_()
            return
        port = m.group(1) or ("443" if url.startswith(("https://", "wss://")) else "80")
        if block_all_local or port in blocked_ports:
            route.abort("blockedbyclient")
        else:
            route.continue_()

    context.route(local_re, _handler)


def _install_static_bypass(context: Any, ext_spec: str) -> None:
    """Bypass proxy for specified static file extensions using direct request client."""
    exts = [
        (e.strip().lower() if e.strip().startswith(".") else f".{e.strip().lower()}")
        for e in re.split(r"[;,\s]+", ext_spec or "")
        if e.strip()
    ]
    if not exts:
        return

    escaped = "|".join(re.escape(e) for e in exts)
    pat = re.compile(rf"^https?://[^?#]+?(?:{escaped})(?:[?#].*)?$", re.I)

    def _handler(route: Any) -> None:
        req = route.request
        if req.method != "GET":
            route.continue_()
            return
        try:
            resp = context.request.fetch(req)
            route.fulfill(response=resp)
        except Exception:
            route.continue_()

    context.route(pat, _handler)


_SEARCH_ENGINE_SPECS: dict[str, dict[str, str]] = {
    "google": {
        "name": "Google",
        "keyword": "google.com",
        "url": "https://www.google.com/search?q=%s",
    },
    "bing": {
        "name": "Microsoft Bing",
        "keyword": "bing.com",
        "url": "https://www.bing.com/search?q=%s",
    },
    "duckduckgo": {
        "name": "DuckDuckGo",
        "keyword": "duckduckgo.com",
        "url": "https://duckduckgo.com/?q=%s",
    },
    "coccoc": {
        "name": "Cốc Cốc",
        "keyword": "coccoc.com",
        "url": "https://coccoc.com/search#query=%s",
    },
    "yahoo": {
        "name": "Yahoo!",
        "keyword": "yahoo.com",
        "url": "https://search.yahoo.com/search?p=%s",
    },
}


def _is_chrome_search_engine_configured(user_data_dir: str | Path, keyword: str) -> bool:
    prefs_path = Path(user_data_dir) / "Default" / "Preferences"
    if not prefs_path.is_file():
        return False
    try:
        data = json.loads(prefs_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(data, dict):
        return False

    secure_data: dict[str, Any] = {}
    secure_path = Path(user_data_dir) / "Default" / "Secure Preferences"
    if secure_path.is_file():
        try:
            loaded_secure = json.loads(secure_path.read_text(encoding="utf-8"))
            if isinstance(loaded_secure, dict):
                secure_data = loaded_secure
        except (OSError, json.JSONDecodeError):
            secure_data = {}

    dsp_data = data.get("default_search_provider_data")
    dsp_data = dsp_data if isinstance(dsp_data, dict) else {}
    sec_dsp_data = secure_data.get("default_search_provider_data")
    sec_dsp_data = sec_dsp_data if isinstance(sec_dsp_data, dict) else {}

    provider: dict[str, Any] = {}
    for candidate in (
        dsp_data.get("mirrored_template_url_data"),
        dsp_data.get("template_url_data"),
        sec_dsp_data.get("template_url_data"),
    ):
        if isinstance(candidate, dict) and candidate:
            provider = candidate
            break

    dsp = data.get("default_search_provider")
    dsp_guid = dsp.get("guid") if isinstance(dsp, dict) else ""
    has_guid = bool(dsp_guid or provider.get("sync_guid"))
    kw = str(provider.get("keyword") or "").strip().lower()
    url = str(provider.get("url") or "").strip().lower()
    return bool(has_guid and kw == keyword.strip().lower() and url != "http://{searchterms}")


_QUERY_SEARCH_ENGINES_JS = """async (kw) => {
  const {sendWithPromise} = await import('chrome://resources/js/cr.js');
  const list = await sendWithPromise('getSearchEnginesList');
  const all = [
    ...(list.defaults || []),
    ...(list.actives || []),
    ...(list.others || []),
  ];
  const hit = all.find(x => (x.keyword || '').toLowerCase() === kw.toLowerCase());
  return {
    total: all.length,
    exists: Boolean(hit),
    isDefault: Boolean(hit && (hit.default || hit.isDefault)),
  };
}"""


def _wait_ms(page: Any, ms: int) -> None:
    if hasattr(page, "wait_for_timeout"):
        page.wait_for_timeout(ms)
    else:
        time.sleep(ms / 1000.0)


def _fill_search_engine_field(dialog: Any, field_id: str, fallback_index: int, value: str) -> None:
    try:
        dialog.locator(f"cr-input#{field_id} input, #{field_id} input").first.fill(value, timeout=3000)
    except Exception:
        dialog.locator("input").nth(fallback_index).fill(value, timeout=3000)


def _has_visible_entry(entries: Any) -> bool:
    try:
        if entries.count() <= 0:
            return False
        first = entries.first
        if hasattr(first, "is_visible"):
            return bool(first.is_visible())
        return True
    except Exception:
        return False


def _query_search_engine_status(page: Any, keyword: str) -> dict[str, Any] | None:
    try:
        res = page.evaluate(_QUERY_SEARCH_ENGINES_JS, keyword)
        if isinstance(res, dict):
            return res
    except Exception:
        return None
    return None


def _ensure_chrome_search_engine(
    primary_page: Any,
    user_data_dir: str | Path,
    engine_choice: str,
) -> bool:
    """Configure Chromium's real default Search Engine (replacing ungoogled-chromium 'No Search')."""
    key = (engine_choice or "google").strip().lower()
    spec = _SEARCH_ENGINE_SPECS.get(key)
    if spec is None:
        return False
    if _is_chrome_search_engine_configured(user_data_dir, spec["keyword"]):
        return False
    if not (
        hasattr(primary_page, "goto")
        and hasattr(primary_page, "evaluate")
        and hasattr(primary_page, "locator")
    ):
        return False

    try:
        primary_page.goto("chrome://settings/searchEngines", wait_until="domcontentloaded", timeout=15000)
        status: dict[str, Any] | None = None
        for _ in range(15):
            cur = _query_search_engine_status(primary_page, spec["keyword"])
            if cur is not None and int(cur.get("total") or 0) > 0:
                status = cur
                break
            _wait_ms(primary_page, 300)
        if status is None:
            logger.warning("Timed out waiting for Chrome search engines list while setting '%s'", key)
            return False
        if status.get("isDefault"):
            _wait_ms(primary_page, 350)
            return True

        if not status.get("exists"):
            try:
                primary_page.locator("cr-button#addSearchEngine, button#addSearchEngine").first.click(timeout=6000)
            except Exception:
                if not hasattr(primary_page, "get_by_role"):
                    raise
                primary_page.get_by_role("button", name="Add").first.click(timeout=4000)

            dialog = primary_page.locator("settings-search-engine-edit-dialog, search-engine-edit-dialog").first
            _fill_search_engine_field(dialog, "searchEngine", 0, spec["name"])
            _fill_search_engine_field(dialog, "keyword", 1, spec["keyword"])
            _fill_search_engine_field(dialog, "queryUrl", 2, spec["url"])

            action_btn = dialog.locator("cr-button#actionButton, button#actionButton").first
            if hasattr(action_btn, "is_enabled"):
                for _ in range(15):
                    try:
                        if action_btn.is_enabled():
                            break
                    except Exception:
                        pass
                    _wait_ms(primary_page, 200)
            action_btn.click(timeout=4000)

            for _ in range(12):
                cur = _query_search_engine_status(primary_page, spec["keyword"])
                if cur is not None and cur.get("exists"):
                    status = cur
                    break
                _wait_ms(primary_page, 250)
            if status.get("isDefault"):
                _wait_ms(primary_page, 350)
                return True

        entries = primary_page.locator("settings-search-engine-entry, search-engine-entry").filter(
            has_text=spec["keyword"]
        )
        if not _has_visible_entry(entries):
            expand_btns = primary_page.locator(
                "cr-expand-button#expandList:not([expanded]), "
                "settings-search-engines-list cr-expand-button:not([expanded])"
            )
            for _ in range(4):
                try:
                    if expand_btns.count() <= 0:
                        break
                    expand_btns.first.click(timeout=2000)
                    _wait_ms(primary_page, 250)
                    if _has_visible_entry(entries):
                        break
                except Exception:
                    break

        try:
            if entries.count() == 0:
                entries = primary_page.locator("settings-search-engine-entry, search-engine-entry").filter(
                    has_text=spec["name"]
                )
        except Exception:
            pass

        entry = entries.first
        entry.locator("cr-icon-button#moreActions, button#moreActions, cr-icon-button").last.click(timeout=5000)

        try:
            primary_page.locator(
                "button#makeDefault:visible, [role='menuitem']#makeDefault:visible"
            ).first.click(timeout=4000)
        except Exception:
            try:
                primary_page.locator("button#makeDefault, [role='menuitem']#makeDefault").first.click(timeout=3000)
            except Exception:
                if not hasattr(primary_page, "get_by_role"):
                    raise
                primary_page.get_by_role("menuitem", name="Make default").first.click(timeout=3000)

        for _ in range(12):
            cur = _query_search_engine_status(primary_page, spec["keyword"])
            if cur is not None and cur.get("isDefault"):
                _wait_ms(primary_page, 400)
                return True
            _wait_ms(primary_page, 250)

        logger.warning("Chrome search engine '%s' was not confirmed as default", key)
        return False
    except Exception as exc:
        logger.warning("Could not apply Chrome search engine '%s': %s", key, exc)
        return False


def _build_native_prereq_args(user_data_dir: str, *, headless_mode: bool) -> list[str]:
    args: list[str] = [
        f"--user-data-dir={user_data_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-session-crashed-bubble",
        "--remote-debugging-pipe",
        "--lang=en-US",
        "--window-size=1280,900",
    ]
    if os.name != "nt":
        args.insert(0, "--no-sandbox")
    args.append("--headless=new" if headless_mode else "--window-position=-32000,-32000")
    return args


def _sanitize_offscreen_window_placement(user_data_dir: str | Path) -> None:
    prefs_path = Path(user_data_dir) / "Default" / "Preferences"
    if not prefs_path.is_file():
        return
    try:
        data = json.loads(prefs_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(data, dict):
        return
    browser_cfg = data.get("browser")
    if not isinstance(browser_cfg, dict):
        return
    wp = browser_cfg.get("window_placement")
    if not isinstance(wp, dict):
        return
    try:
        left = int(wp.get("left", 0))
        top = int(wp.get("top", 0))
    except (TypeError, ValueError):
        return
    if left < -1000 or top < -1000:
        del browser_cfg["window_placement"]
        try:
            prefs_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            logger.warning("Could not sanitize offscreen window_placement in %s: %s", prefs_path, exc)


def _pick_free_port(preferred_start: int = 9222) -> int:
    for port in range(preferred_start, preferred_start + 80):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _fetch_devtools_ws_url(remote_port: int | None, timeout: float = 2.0) -> str | None:
    if not remote_port:
        return None
    deadline = time.perf_counter() + timeout
    url = f"http://127.0.0.1:{int(remote_port)}/json/version"
    while time.perf_counter() < deadline:
        try:
            resp = httpx.get(url, timeout=0.5, trust_env=False)
            if resp.status_code == 200:
                data = resp.json()
                ws_url = str(data.get("webSocketDebuggerUrl") or "").strip()
                if ws_url:
                    return ws_url
        except Exception:
            pass
        time.sleep(0.12)
    return None


def _parse_arg_tokens(value: list[str] | str | None) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        try:
            return [tok.strip() for tok in shlex.split(value) if tok.strip()]
        except ValueError:
            return [tok.strip() for tok in value.split() if tok.strip()]
    return [str(tok).strip() for tok in value if str(tok).strip()]


class ProfileSession:
    """Owns one running Playwright persistent browser context on a dedicated thread."""

    def __init__(
        self,
        profile: dict[str, Any],
        store: ProfileStore,
        on_exit: Any,
        *,
        remote_port: int | None = None,
        window_size_override: tuple[int, int] | None = None,
        window_pos_override: tuple[int, int] | None = None,
        window_scale_override: float | None = None,
        addition_args: list[str] | None = None,
        skip_proxy_check: bool = False,
        extension_paths: list[str] | None = None,
    ) -> None:
        self.profile = profile
        self.profile_id: str = profile["id"]
        self.store = store
        self._on_exit = on_exit
        self.remote_port: int | None = remote_port
        self.window_size_override = window_size_override
        self.window_pos_override = window_pos_override
        self.window_scale_override = window_scale_override
        self.addition_args: list[str] = list(addition_args or [])
        self.skip_proxy_check = bool(skip_proxy_check)
        self.extension_paths: list[str] = list(extension_paths or [])

        self._cmd_queue: queue.Queue[_Command] = queue.Queue()
        self._ready_event = threading.Event()
        self._stop_event = threading.Event()
        self._launch_error: str | None = None
        self._allow_internal_tabs: bool = False
        self.launch_mode: str = "playwright"
        self._launched_args: list[str] = []

        self.started_at: str = utc_now_iso()
        self.current_url: str = profile.get("start_url") or ""
        self.tab_count: int = 1
        self.status: str = "starting"
        self.websocket_debugging_url: str | None = None
        self.driver_path: str = ""
        self.exec_time_ms: int = 0
        self.process_id: int = 0
        self.window_handle: int = 0

        self._thread = threading.Thread(
            target=self._run,
            name=f"browser-profile-{self.profile_id}",
            daemon=True,
        )

    def start(self, timeout: float = 120.0) -> None:
        self._thread.start()
        if not self._ready_event.wait(timeout=timeout):
            raise TimeoutError("Khởi chạy trình duyệt quá thời gian chờ")
        if self._launch_error:
            raise RuntimeError(self._launch_error)

    def send_command(self, action: str, payload: Any = None, timeout: float = 15.0) -> Any:
        if self._stop_event.is_set() or not self._thread.is_alive():
            raise RuntimeError("Trình duyệt profile này đã đóng")
        cmd = _Command(action=action, payload=payload)
        self._cmd_queue.put(cmd)
        return cmd.future.result(timeout=timeout)

    def stop(self, timeout: float = 10.0) -> None:
        if not self._thread.is_alive():
            return
        try:
            self.send_command("stop", timeout=timeout)
        except Exception:
            self._stop_event.set()
        self._thread.join(timeout=timeout)

    def info(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "status": self.status,
            "started_at": self.started_at,
            "current_url": self.current_url,
            "tab_count": self.tab_count,
            "browser": (self.profile.get("software", {}).get("browser") or "chrome"),
            "remote_port": self.remote_port,
            "debug_url": f"http://127.0.0.1:{self.remote_port}" if self.remote_port else None,
            "websocket_debugging_url": self.websocket_debugging_url,
            "driver_path": self.driver_path,
            "exec_time_ms": self.exec_time_ms,
            "process_id": self.process_id,
            "window_handle": self.window_handle,
            "launch_mode": self.launch_mode,
        }

    def _prepare_camoufox_fingerprint(self, max_display: tuple[int, int] | None) -> dict[str, Any]:
        from camoufox.fingerprints import Screen, generate_fingerprint, handle_window_size

        hw = self.profile.get("hardware", {})
        sw = self.profile.get("software", {})
        os_name = normalize_os_for_engine(sw.get("os") or "windows")

        saved_fp = self.store.load_fingerprint(self.profile_id)
        if saved_fp is None:
            w = hw.get("screen_width")
            h = hw.get("screen_height")
            screen_obj = None
            window_tuple = None
            if w and h:
                cw = min(int(w), max_display[0]) if max_display else int(w)
                ch = min(int(h), max_display[1]) if max_display else int(h)
                screen_obj = Screen(max_width=cw, max_height=ch)
                if hw.get("match_window_size", True):
                    window_tuple = (cw, ch)
            elif max_display:
                screen_obj = Screen(max_width=max_display[0], max_height=max_display[1])
            saved_fp = generate_fingerprint(os=os_name, screen=screen_obj, window=window_tuple)
            self.store.save_fingerprint(self.profile_id, saved_fp)

        if max_display:
            win = saved_fp.get("window") or {}
            ow = win.get("outerWidth") or 0
            oh = win.get("outerHeight") or 0
            if (ow and ow > max_display[0]) or (oh and oh > max_display[1]):
                handle_window_size(
                    saved_fp,
                    min(ow or max_display[0], max_display[0]),
                    min(oh or max_display[1], max_display[1]),
                )
        return saved_fp

    def _should_use_native_chrome(self) -> bool:
        sw = self.profile.get("software", {})
        hw = self.profile.get("hardware", {})
        conn = self.profile.get("connection", {})
        quick = self.profile.get("quick", {})
        browser_type = (sw.get("browser") or "chrome").lower()
        tab_mode = quick.get("tab_mode", "single_initial")
        if browser_type != "chrome":
            return False
        if tab_mode == "single_locked":
            return False
        if bool(hw.get("allow_js_gpu_fallback", False)):
            return False
        if bool(conn.get("proxy_enabled")) and bool(str(conn.get("static_bypass_extensions") or "").strip()):
            return False
        return True

    def _prepare_native_chrome_prereqs(
        self,
        exe_path: str,
        bdir: str,
        launch_args: list[str],
        env: dict[str, str] | None,
        search_choice: str,
    ) -> None:
        del launch_args  # Minimal clean args are constructed per pass
        pending = self.store.load_pending_cookies(self.profile_id)
        spec = _SEARCH_ENGINE_SPECS.get(search_choice) if search_choice != "default" else None
        needs_search = bool(spec and not _is_chrome_search_engine_configured(bdir, spec["keyword"]))
        if not pending and not needs_search:
            return

        cookies_pending = list(pending) if pending else []

        def _run_pass(*, headless_mode: bool) -> bool:
            nonlocal cookies_pending
            pw = None
            ctx = None
            search_ok = False
            try:
                from playwright.sync_api import sync_playwright

                pw = sync_playwright().start()
                kw: dict[str, Any] = {
                    "user_data_dir": bdir,
                    "executable_path": exe_path,
                    "headless": headless_mode,
                    "no_viewport": True,
                    "ignore_default_args": True,
                    "args": _build_native_prereq_args(bdir, headless_mode=headless_mode),
                }
                if env is not None:
                    kw["env"] = env
                ctx = pw.chromium.launch_persistent_context(**kw)
                pages = list(ctx.pages)
                pg = pages[0] if pages else ctx.new_page()
                if cookies_pending:
                    try:
                        ctx.add_cookies(cookies_pending)
                        self.store.clear_pending_cookies(self.profile_id)
                        cookies_pending = []
                    except Exception as exc:
                        logger.warning("Pre-setup pending cookies failed for %s: %s", self.profile_id, exc)
                if needs_search:
                    search_ok = _ensure_chrome_search_engine(pg, bdir, search_choice)
            except Exception as exc:
                mode_label = "headless" if headless_mode else "offscreen"
                logger.warning(
                    "Native Chrome %s pre-setup warning for %s: %s",
                    mode_label,
                    self.profile_id,
                    exc,
                )
            finally:
                if ctx is not None:
                    try:
                        ctx.close()
                    except Exception:
                        pass
                if pw is not None:
                    try:
                        pw.stop()
                    except Exception:
                        pass
                if not headless_mode:
                    _sanitize_offscreen_window_placement(bdir)
                time.sleep(0.25)
            return search_ok

        _run_pass(headless_mode=True)
        still_needs_search = bool(spec and not _is_chrome_search_engine_configured(bdir, spec["keyword"]))
        if still_needs_search:
            logger.warning(
                "Headless pre-setup did not persist Chrome search engine '%s' for %s; retrying offscreen",
                search_choice,
                self.profile_id,
            )
            _run_pass(headless_mode=False)

    def _terminate_native_proc(self, proc: subprocess.Popen[Any]) -> None:
        if proc.poll() is not None:
            return
        hwnds = _find_windows_for_pid(int(proc.pid))
        if hwnds:
            _close_hwnds_gracefully(hwnds)
            try:
                proc.wait(timeout=4.0)
                return
            except subprocess.TimeoutExpired:
                pass
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
            return
        except Exception:
            pass
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5.0,
                )
                return
            except Exception:
                pass
        try:
            proc.kill()
        except Exception:
            pass

    def _run_native_chrome(
        self,
        t0: float,
        resolved_geo: dict[str, Any] | None,
    ) -> None:
        sw = self.profile.get("software", {})
        conn = self.profile.get("connection", {})
        bdir = str(self.store.browser_data_dir(self.profile_id))
        Path(bdir).mkdir(parents=True, exist_ok=True)
        proc: subprocess.Popen[Any] | None = None
        socks_relay: LocalSocks5HttpRelay | None = None

        try:
            ch_info = find_installed_chromium()
            if not ch_info.get("installed") or not ch_info.get("path"):
                raise RuntimeError(
                    "Chưa tải trình duyệt Chrome (Fingerprint-Chromium). Vui lòng bấm Kiểm tra / Tải Engine."
                )
            exe_path = str(ch_info["path"])
            self.driver_path = exe_path
            ch_ver = ch_info.get("version") or ""
            ch_has_mem = bool(ch_info.get("supports_memory_flag"))
            max_display = _get_max_display()

            proxy_override: dict[str, str] | None = None
            ptype = (conn.get("proxy_type") or "http").lower()
            if (
                conn.get("proxy_enabled")
                and ptype in ("socks5", "http", "https")
                and conn.get("proxy_username")
            ):
                socks_relay = LocalSocks5HttpRelay(
                    upstream_host=conn["proxy_host"],
                    upstream_port=int(conn["proxy_port"]),
                    username=conn.get("proxy_username", ""),
                    password=conn.get("proxy_password", ""),
                    upstream_type=ptype,
                )
                socks_relay.start()
                proxy_override = {"server": socks_relay.local_http_url}
                if conn.get("proxy_bypass"):
                    proxy_override["bypass"] = conn["proxy_bypass"]

            launch_kwargs = build_chromium_launch_kwargs(
                self.profile,
                bdir,
                executable_path=exe_path,
                resolved_geo=resolved_geo,
                proxy_override=proxy_override,
                remote_port=self.remote_port,
                max_display=max_display,
                chrome_version=ch_ver,
                supports_memory_flag=ch_has_mem,
                window_size_override=self.window_size_override,
                window_pos_override=self.window_pos_override,
                window_scale_override=self.window_scale_override,
                addition_args=self.addition_args,
                extension_paths=self.extension_paths,
                include_debugging_pipe=False,
            )
            native_args = list(launch_kwargs.get("args") or [])
            env_dict = launch_kwargs.get("env")

            search_choice = str(sw.get("search_engine") or "google").strip().lower()
            self._prepare_native_chrome_prereqs(exe_path, bdir, native_args, env_dict, search_choice)

            start_url = (self.profile.get("start_url") or "").strip()
            if start_url and start_url.lower() not in ("chrome://newtab", "local", "local:newtab", "about:blank"):
                native_args.append(start_url)
                self.current_url = start_url
            else:
                self.current_url = "chrome://newtab"

            popen_kw: dict[str, Any] = {"close_fds": True}
            if env_dict is not None:
                popen_kw["env"] = env_dict
            proc = subprocess.Popen([exe_path, *native_args], **popen_kw)

            self.launch_mode = "native"
            self._launched_args = list(native_args)
            self.process_id = int(proc.pid)

            for _ in range(15):
                if proc.poll() is not None:
                    break
                hwnds = _find_windows_for_pid(self.process_id)
                if hwnds:
                    self.window_handle = hwnds[0]
                    break
                time.sleep(0.1)

            if self.remote_port:
                self.websocket_debugging_url = _fetch_devtools_ws_url(self.remote_port)

            self.exec_time_ms = int((time.perf_counter() - t0) * 1000)
            self.status = "running"
            self.store.touch_last_opened(self.profile_id)
            self._ready_event.set()

            while not self._stop_event.is_set() and proc.poll() is None:
                try:
                    cmd = self._cmd_queue.get(timeout=0.25)
                except queue.Empty:
                    continue
                self._handle_native_command(cmd, proc, exe_path, bdir, env_dict)

        except Exception as exc:
            self._launch_error = str(exc)
            self.status = "error"
            self._ready_event.set()
        finally:
            self.status = "stopping"
            if proc is not None and self._stop_event.is_set():
                self._terminate_native_proc(proc)
            if socks_relay is not None:
                socks_relay.stop()
            self.status = "stopped"
            self._stop_event.set()
            if not self._ready_event.is_set():
                self._ready_event.set()
            self._on_exit(self.profile_id, self)

    def _handle_native_command(
        self,
        cmd: _Command,
        proc: subprocess.Popen[Any],
        exe_path: str,
        bdir: str,
        env_dict: dict[str, str] | None,
    ) -> None:
        try:
            if cmd.action == "stop":
                self._stop_event.set()
                self._terminate_native_proc(proc)
                cmd.future.set_result(True)
            elif cmd.action == "focus":
                hwnds = _find_windows_for_pid(self.process_id)
                if hwnds:
                    self.window_handle = hwnds[0]
                    _focus_hwnd(hwnds[0])
                elif self.window_handle:
                    _focus_hwnd(self.window_handle)
                cmd.future.set_result(True)
            elif cmd.action == "navigate":
                url = str(cmd.payload or "").strip()
                if url and not url.startswith(("http://", "https://", "about:", "data:", "file:")) and "://" not in url:
                    url = f"https://{url}"
                popen_kw: dict[str, Any] = {"close_fds": True}
                if env_dict is not None:
                    popen_kw["env"] = env_dict
                subprocess.Popen([exe_path, f"--user-data-dir={bdir}", url], **popen_kw)
                self.current_url = url
                hwnds = _find_windows_for_pid(self.process_id)
                if hwnds:
                    self.window_handle = hwnds[0]
                    _focus_hwnd(hwnds[0])
                cmd.future.set_result(url)
            elif cmd.action == "open_tabs":
                urls = [str(u).strip() for u in ((cmd.payload or {}).get("urls") or []) if str(u).strip()]
                if urls:
                    popen_kw = {"close_fds": True}
                    if env_dict is not None:
                        popen_kw["env"] = env_dict
                    subprocess.Popen([exe_path, f"--user-data-dir={bdir}", *urls], **popen_kw)
                    self.current_url = urls[0]
                    hwnds = _find_windows_for_pid(self.process_id)
                    if hwnds:
                        self.window_handle = hwnds[0]
                        _focus_hwnd(hwnds[0])
                cmd.future.set_result({"opened": urls, "errors": []})
            elif cmd.action == "run_diagnostics":
                hwnds = _find_windows_for_pid(self.process_id)
                if hwnds:
                    self.window_handle = hwnds[0]
                win_rect, cli_rect = _get_hwnd_geometry(self.window_handle) if self.window_handle else (None, None)
                cmd.future.set_result(
                    {
                        "native": True,
                        "launch_args": list(self._launched_args),
                        "process_id": self.process_id,
                        "window_rect": win_rect,
                        "client_rect": cli_rect,
                    }
                )
            elif cmd.action == "export_cookies":
                cmd.future.set_result([])
            elif cmd.action == "import_cookies":
                cookies = list(cmd.payload or [])
                self.store.save_pending_cookies(self.profile_id, cookies)
                cmd.future.set_result(len(cookies))
            else:
                cmd.future.set_exception(ValueError(f"Unknown command: {cmd.action}"))
        except Exception as exc:
            if not cmd.future.done():
                cmd.future.set_exception(exc)

    def _run(self) -> None:
        t0 = time.perf_counter()
        sw = self.profile.get("software", {})
        conn = self.profile.get("connection", {})
        quick = self.profile.get("quick", {})
        browser_type = (sw.get("browser") or "chrome").lower()
        tab_mode = quick.get("tab_mode", "single_initial")
        bdir = str(self.store.browser_data_dir(self.profile_id))

        proxy_url = build_proxy_url(conn)
        needs_geo = bool(
            proxy_url
            and not self.skip_proxy_check
            and (
                conn.get("timezone_from_ip", True)
                or sw.get("auto_locale_from_ip", True)
                or conn.get("geo_from_ip", True)
                or conn.get("webrtc_mode", "base_on_ip") == "base_on_ip"
            )
        )
        resolved_geo = _resolve_proxy_geo(proxy_url) if needs_geo and proxy_url else None

        if self._should_use_native_chrome():
            self._run_native_chrome(t0, resolved_geo)
            return

        from playwright.sync_api import sync_playwright

        pw = None
        context = None
        socks_relay: LocalSocks5HttpRelay | None = None
        closed_by_browser = threading.Event()

        try:
            pw = sync_playwright().start()

            hw = self.profile.get("hardware", {})
            os_name = normalize_os_for_engine(sw.get("os") or "windows")
            allow_js_fallback = bool(hw.get("allow_js_gpu_fallback", False))
            apply_webgl_js = False
            apply_memory_js = False
            max_display = _get_max_display()

            if browser_type == "firefox":
                apply_fpgen_py315_patch()
                from camoufox.pkgman import launch_path as camoufox_launch_path
                from camoufox.sync_api import NewBrowser

                try:
                    self.driver_path = str(camoufox_launch_path())
                except Exception:
                    self.driver_path = ""

                fp = dict(self._prepare_camoufox_fingerprint(max_display))
                wmeta_mode = hw.get("webgl_metadata_mode", "masked")
                if hw.get("audio_mode", "noise") == "real":
                    fp = {k: v for k, v in fp.items() if not k.startswith("AudioContext:")}
                if wmeta_mode == "real":
                    fp = {
                        k: v
                        for k, v in fp.items()
                        if not k.lower().startswith(("webgl:", "webgl2:"))
                    }
                use_webgl_cfg = wmeta_mode == "masked"
                if use_webgl_cfg and hw.get("webgl_vendor") and hw.get("webgl_renderer"):
                    use_webgl_cfg = is_native_camoufox_gpu(
                        os_name, hw["webgl_vendor"], hw["webgl_renderer"]
                    )
                    if not use_webgl_cfg and allow_js_fallback:
                        apply_webgl_js = True
                launch_kwargs = build_camoufox_launch_kwargs(
                    self.profile,
                    bdir,
                    fingerprint=fp,
                    max_display=max_display,
                    resolved_geo=resolved_geo,
                    use_webgl_config=use_webgl_cfg,
                )
                context = NewBrowser(pw, **launch_kwargs)
            else:
                ch_info = find_installed_chromium()
                if not ch_info.get("installed") or not ch_info.get("path"):
                    raise RuntimeError(
                        "Chưa tải trình duyệt Chrome (Fingerprint-Chromium). Vui lòng bấm Kiểm tra / Tải Engine."
                    )

                self.driver_path = str(ch_info["path"])
                ch_ver = ch_info.get("version") or ""
                ch_has_mem = bool(ch_info.get("supports_memory_flag"))
                if (
                    allow_js_fallback
                    and hw.get("webgl_metadata_mode", "masked") == "masked"
                    and hw.get("webgl_renderer")
                    and not is_chrome_cpp_gpu(
                        os_name,
                        hw.get("webgl_vendor", ""),
                        hw.get("webgl_renderer", ""),
                        chrome_version=ch_ver,
                    )
                ):
                    apply_webgl_js = True
                if allow_js_fallback and not ch_has_mem and hw.get("device_memory"):
                    apply_memory_js = True

                proxy_override: dict[str, str] | None = None
                ptype = (conn.get("proxy_type") or "http").lower()
                if (
                    conn.get("proxy_enabled")
                    and ptype in ("socks5", "http", "https")
                    and conn.get("proxy_username")
                ):
                    socks_relay = LocalSocks5HttpRelay(
                        upstream_host=conn["proxy_host"],
                        upstream_port=int(conn["proxy_port"]),
                        username=conn.get("proxy_username", ""),
                        password=conn.get("proxy_password", ""),
                        upstream_type=ptype,
                    )
                    socks_relay.start()
                    proxy_override = {"server": socks_relay.local_http_url}
                    if conn.get("proxy_bypass"):
                        proxy_override["bypass"] = conn["proxy_bypass"]

                launch_kwargs = build_chromium_launch_kwargs(
                    self.profile,
                    bdir,
                    executable_path=ch_info["path"],
                    resolved_geo=resolved_geo,
                    proxy_override=proxy_override,
                    remote_port=self.remote_port,
                    max_display=max_display,
                    chrome_version=ch_ver,
                    supports_memory_flag=ch_has_mem,
                    window_size_override=self.window_size_override,
                    window_pos_override=self.window_pos_override,
                    window_scale_override=self.window_scale_override,
                    addition_args=self.addition_args,
                    extension_paths=self.extension_paths,
                )
                context = pw.chromium.launch_persistent_context(**launch_kwargs)

            init_js = _build_optional_init_script(
                self.profile,
                browser_type,
                apply_webgl_js=apply_webgl_js,
                apply_memory_js=apply_memory_js,
            )
            if init_js:
                context.add_init_script(init_js)

            _install_port_scan_blocker(context, conn.get("block_port_scan", ""))
            if conn.get("proxy_enabled") and conn.get("static_bypass_extensions"):
                _install_static_bypass(context, conn["static_bypass_extensions"])

            pages = list(context.pages)
            primary_page = pages[0] if pages else context.new_page()
            for extra in pages[1:]:
                try:
                    extra.close()
                except Exception:
                    pass

            pending = self.store.load_pending_cookies(self.profile_id)
            if pending:
                try:
                    context.add_cookies(pending)
                    self.store.clear_pending_cookies(self.profile_id)
                except Exception as exc:
                    logger.warning("Failed to inject pending cookies for %s: %s", self.profile_id, exc)

            if tab_mode == "single_locked":
                def _on_new_page(new_pg: Any) -> None:
                    if new_pg is not primary_page and not self._allow_internal_tabs:
                        try:
                            new_pg.close()
                        except Exception:
                            pass

                context.on("page", _on_new_page)

            context.on("close", lambda *_args: closed_by_browser.set())

            if browser_type == "chrome":
                search_choice = str(sw.get("search_engine") or "google").strip().lower()
                _ensure_chrome_search_engine(primary_page, bdir, search_choice)

            start_url = (self.profile.get("start_url") or "").strip()
            if start_url.lower() in ("local", "local:newtab"):
                start_url = "chrome://newtab" if browser_type != "firefox" else "about:blank"
            elif browser_type == "firefox" and start_url.lower().startswith("chrome://"):
                start_url = "about:blank"
            if start_url and start_url != "about:blank":
                try:
                    primary_page.goto(start_url, wait_until="domcontentloaded", timeout=25000)
                except Exception as nav_exc:
                    logger.warning("Initial navigation warning (%s): %s", start_url, nav_exc)
            elif primary_page.url.startswith("chrome://settings"):
                try:
                    primary_page.goto("about:blank", wait_until="domcontentloaded", timeout=5000)
                except Exception:
                    pass

            try:
                self.current_url = primary_page.url
                self.tab_count = len(context.pages)
            except Exception:
                pass

            if self.remote_port and browser_type != "firefox":
                self.websocket_debugging_url = _fetch_devtools_ws_url(self.remote_port)

            self.exec_time_ms = int((time.perf_counter() - t0) * 1000)
            self.status = "running"
            self.store.touch_last_opened(self.profile_id)
            self._ready_event.set()

            while not self._stop_event.is_set() and not closed_by_browser.is_set():
                while True:
                    try:
                        cmd = self._cmd_queue.get_nowait()
                    except queue.Empty:
                        break
                    self._handle_command(cmd, context, primary_page)

                if self._stop_event.is_set() or closed_by_browser.is_set():
                    break

                try:
                    context._sync(asyncio.sleep(0.25))
                except Exception:
                    break

                try:
                    live_pages = context.pages
                    self.tab_count = len(live_pages)
                    if self.tab_count == 0:
                        break
                    active_page = primary_page if not primary_page.is_closed() else live_pages[0]
                    primary_page = active_page
                    self.current_url = active_page.url
                except Exception:
                    break

        except Exception as exc:
            self._launch_error = str(exc)
            self.status = "error"
            self._ready_event.set()
        finally:
            self.status = "stopping"
            if context is not None:
                try:
                    snap = context.cookies()
                    if isinstance(snap, list):
                        self.store.save_cookies_snapshot(self.profile_id, snap)
                except Exception:
                    pass
                try:
                    context.close()
                except Exception:
                    pass
            if pw is not None:
                try:
                    pw.stop()
                except Exception:
                    pass
            if socks_relay is not None:
                socks_relay.stop()
            self.status = "stopped"
            self._stop_event.set()
            if not self._ready_event.is_set():
                self._ready_event.set()
            self._on_exit(self.profile_id, self)

    def _handle_command(self, cmd: _Command, context: Any, primary_page: Any) -> None:
        try:
            if cmd.action == "stop":
                self._stop_event.set()
                cmd.future.set_result(True)
            elif cmd.action == "export_cookies":
                cookies = context.cookies()
                cmd.future.set_result(cookies)
            elif cmd.action == "import_cookies":
                cookies = cmd.payload
                context.add_cookies(cookies)
                cmd.future.set_result(len(cookies))
            elif cmd.action == "navigate":
                url = str(cmd.payload or "").strip()
                if url and not url.startswith(("http://", "https://", "about:", "data:", "file:")) and "://" not in url:
                    url = f"https://{url}"
                target = primary_page if not primary_page.is_closed() else context.pages[0]
                target.goto(url, wait_until="domcontentloaded", timeout=25000)
                self.current_url = target.url
                cmd.future.set_result(self.current_url)
            elif cmd.action == "focus":
                target = primary_page if not primary_page.is_closed() else context.pages[0]
                target.bring_to_front()
                cmd.future.set_result(True)
            elif cmd.action == "run_diagnostics":
                include_tls = bool((cmd.payload or {}).get("include_tls", True))
                self._allow_internal_tabs = True
                diag_page = None
                try:
                    diag_page = context.new_page()
                    diag_page.goto("about:blank", wait_until="domcontentloaded", timeout=10000)
                    telemetry = diag_page.evaluate(COLLECT_BROWSER_TELEMETRY_JS)
                    if not isinstance(telemetry, dict):
                        telemetry = {}
                    tls_info: dict[str, Any] | None = None
                    if include_tls:
                        last_err: dict[str, Any] | None = None
                        for probe_url in TLS_PROBE_URLS:
                            try:
                                diag_page.goto(probe_url, wait_until="domcontentloaded", timeout=10000)
                                body_text = diag_page.evaluate("() => document.body ? document.body.innerText : ''")
                                parsed_tls = parse_tls_probe_response(str(body_text or ""), probe_url)
                                if parsed_tls.get("ok"):
                                    tls_info = parsed_tls
                                    break
                                last_err = parsed_tls
                            except Exception as tls_exc:
                                last_err = {"ok": False, "source": probe_url, "error": str(tls_exc)}
                        if tls_info is None:
                            tls_info = last_err or {"ok": False, "source": TLS_PROBE_URLS[0], "error": "Không đọc được TLS"}
                    cmd.future.set_result({"telemetry": telemetry, "tls": tls_info})
                finally:
                    if diag_page is not None:
                        try:
                            diag_page.close()
                        except Exception:
                            pass
                    self._allow_internal_tabs = False
            elif cmd.action == "open_tabs":
                urls = [str(u).strip() for u in ((cmd.payload or {}).get("urls") or []) if str(u).strip()]
                self._allow_internal_tabs = True
                opened: list[str] = []
                errors: list[dict[str, str]] = []
                first_page = None
                try:
                    reuse_primary = False
                    try:
                        cur_u = (primary_page.url or "").strip().lower()
                        reuse_primary = (
                            not primary_page.is_closed()
                            and cur_u in ("", "about:blank", "chrome://newtab", "chrome://newtab/", "chrome://new-tab-page/")
                        )
                    except Exception:
                        reuse_primary = False

                    for idx, url in enumerate(urls):
                        try:
                            pg = primary_page if (idx == 0 and reuse_primary) else context.new_page()
                            pg.goto(url, wait_until="commit", timeout=20000)
                            opened.append(url)
                            if first_page is None:
                                first_page = pg
                        except Exception as nav_exc:
                            errors.append({"url": url, "error": str(nav_exc)})

                    if first_page is not None:
                        try:
                            first_page.bring_to_front()
                        except Exception:
                            pass
                    try:
                        self.tab_count = len(context.pages)
                        if first_page is not None and not first_page.is_closed():
                            self.current_url = first_page.url
                    except Exception:
                        pass
                    cmd.future.set_result({"opened": opened, "errors": errors})
                finally:
                    self._allow_internal_tabs = False
            else:
                cmd.future.set_exception(ValueError(f"Unknown command: {cmd.action}"))
        except Exception as exc:
            if not cmd.future.done():
                cmd.future.set_exception(exc)


class BrowserSessionManager:
    """Tracks and controls all active Chrome/Firefox sessions."""

    def __init__(self, store: ProfileStore, engine: EngineManager) -> None:
        self.store = store
        self.engine = engine
        self._lock = threading.RLock()
        self._sessions: dict[str, ProfileSession] = {}

    def _on_session_exit(self, profile_id: str, session: ProfileSession) -> None:
        with self._lock:
            if self._sessions.get(profile_id) is session:
                self._sessions.pop(profile_id, None)

    def list_running(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {pid: sess.info() for pid, sess in self._sessions.items()}

    def is_running(self, profile_id: str) -> bool:
        with self._lock:
            return profile_id in self._sessions

    def set_store(self, new_store: ProfileStore) -> None:
        with self._lock:
            if self._sessions:
                raise RuntimeError("Hãy đóng toàn bộ trình duyệt đang chạy trước khi đổi thư mục dự án.")
            self.store = new_store

    def launch_profile(
        self,
        profile_id: str,
        *,
        replace_active: bool = False,
        remote_port: int | None = None,
        window_size: tuple[int, int] | None = None,
        window_pos: tuple[int, int] | None = None,
        window_scale: float | None = None,
        addition_args: list[str] | str | None = None,
        skip_proxy_check: bool = False,
        default_launch_args: str = "",
    ) -> dict[str, Any]:
        profile = self.store.get_profile(profile_id)
        browser_type = (profile.get("software", {}).get("browser") or "chrome").lower()

        resolved_port: int | None = None
        if remote_port is not None:
            if browser_type != "chrome":
                raise ValueError("Remote debugging port (CDP) hiện chỉ hỗ trợ nhân Chrome.")
            rp = int(remote_port)
            if rp == 0:
                resolved_port = _pick_free_port()
            elif 1 <= rp <= 65535:
                resolved_port = rp
            else:
                raise ValueError("Remote port phải nằm trong khoảng 1..65535 (hoặc 0 để tự chọn)")

        with self._lock:
            existing = self._sessions.get(profile_id)

        if existing is not None:
            existing._ready_event.wait(timeout=30.0)
            if existing.status == "running":
                try:
                    existing.send_command("focus", timeout=5.0)
                except Exception:
                    pass
                return existing.info()

        with self._lock:
            active_others = [pid for pid in self._sessions if pid != profile_id]
            to_stop = [self._sessions[pid] for pid in active_others] if (active_others and replace_active) else []

        if to_stop:
            for sess in to_stop:
                sess.stop(timeout=10.0)

        merged_args = _parse_arg_tokens(default_launch_args) + _parse_arg_tokens(addition_args)
        ext_paths = self.store.get_active_extension_paths(profile.get("group_id") or "")

        with self._lock:
            if profile_id in self._sessions:
                return self._sessions[profile_id].info()
            session = ProfileSession(
                profile,
                self.store,
                self._on_session_exit,
                remote_port=resolved_port,
                window_size_override=window_size,
                window_pos_override=window_pos,
                window_scale_override=window_scale,
                addition_args=merged_args,
                skip_proxy_check=skip_proxy_check,
                extension_paths=ext_paths,
            )
            self._sessions[profile_id] = session

        try:
            session.start(timeout=180.0)
        except Exception:
            with self._lock:
                if self._sessions.get(profile_id) is session:
                    self._sessions.pop(profile_id, None)
            raise

        return session.info()

    def stop_profile(self, profile_id: str) -> dict[str, Any]:
        with self._lock:
            session = self._sessions.get(profile_id)
        if session is None:
            return {"profile_id": profile_id, "status": "stopped"}
        session.stop(timeout=10.0)
        return {"profile_id": profile_id, "status": "stopped"}

    def stop_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
        for sess in sessions:
            try:
                sess.stop(timeout=8.0)
            except Exception:
                pass

    def navigate_profile(self, profile_id: str, url: str) -> dict[str, Any]:
        with self._lock:
            session = self._sessions.get(profile_id)
        if session is None:
            raise RuntimeError("Profile chưa được mở")
        final_url = session.send_command("navigate", payload=url, timeout=30.0)
        return {"profile_id": profile_id, "current_url": final_url}

    def focus_profile(self, profile_id: str) -> dict[str, Any]:
        with self._lock:
            session = self._sessions.get(profile_id)
        if session is None:
            raise RuntimeError("Profile chưa được mở")
        session.send_command("focus", timeout=5.0)
        return {"ok": True}

    def run_profile_diagnostics(
        self,
        profile_id: str,
        *,
        include_tls: bool = True,
        auto_launch: bool = True,
        default_launch_args: str = "",
    ) -> dict[str, Any]:
        profile = self.store.get_profile(profile_id)
        with self._lock:
            session = self._sessions.get(profile_id)
        if session is None:
            if not auto_launch:
                raise RuntimeError("Profile chưa được mở")
            self.launch_profile(
                profile_id,
                replace_active=False,
                default_launch_args=default_launch_args,
            )
            with self._lock:
                session = self._sessions.get(profile_id)
        if session is None:
            raise RuntimeError("Không thể khởi tạo phiên trình duyệt để kiểm tra")

        raw = session.send_command(
            "run_diagnostics",
            payload={"include_tls": bool(include_tls)},
            timeout=45.0,
        )
        ch_info = find_installed_chromium()
        ch_ver = str(ch_info.get("version") or "") or None
        ch_mem = bool(ch_info["supports_memory_flag"]) if "supports_memory_flag" in ch_info else None
        if raw.get("native"):
            report = evaluate_native_chrome_diagnostics(
                profile,
                list(raw.get("launch_args") or []),
                process_id=int(raw.get("process_id") or 0),
                window_rect=raw.get("window_rect"),
                client_rect=raw.get("client_rect"),
                chrome_version=ch_ver,
                supports_memory_flag=ch_mem,
            )
        else:
            report = evaluate_diagnostics_report(
                profile,
                raw.get("telemetry") or {},
                tls_info=raw.get("tls"),
                chrome_version=ch_ver,
                supports_memory_flag=ch_mem,
            )
        report["session"] = session.info()
        return report

    def open_profile_tabs(
        self,
        profile_id: str,
        urls: list[str],
        *,
        auto_launch: bool = True,
        default_launch_args: str = "",
    ) -> dict[str, Any]:
        self.store.get_profile(profile_id)
        with self._lock:
            session = self._sessions.get(profile_id)
        if session is None:
            if not auto_launch:
                raise RuntimeError("Profile chưa được mở")
            self.launch_profile(
                profile_id,
                replace_active=False,
                default_launch_args=default_launch_args,
            )
            with self._lock:
                session = self._sessions.get(profile_id)
        if session is None:
            raise RuntimeError("Không thể khởi tạo phiên trình duyệt để mở trang kiểm tra")

        res = session.send_command("open_tabs", payload={"urls": list(urls)}, timeout=60.0)
        return {**res, "session": session.info()}

    def import_cookies(self, profile_id: str, raw_text: str) -> dict[str, Any]:
        cookies = parse_cookies_input(raw_text)
        with self._lock:
            session = self._sessions.get(profile_id)
        if session is not None and getattr(session, "launch_mode", "playwright") != "native":
            count = session.send_command("import_cookies", payload=cookies, timeout=15.0)
            return {"mode": "live", "count": count}
        self.store.save_pending_cookies(profile_id, cookies)
        return {"mode": "pending", "count": len(cookies)}

    def export_cookies(self, profile_id: str) -> dict[str, Any]:
        with self._lock:
            session = self._sessions.get(profile_id)
        if session is not None and getattr(session, "launch_mode", "playwright") != "native":
            cookies = session.send_command("export_cookies", timeout=15.0)
            return {"source": "live", "cookies": cookies}
        pending = self.store.load_pending_cookies(profile_id)
        if pending:
            return {"source": "pending", "cookies": pending}
        snapshot = self.store.load_cookies_snapshot(profile_id)
        if snapshot:
            return {"source": "snapshot", "cookies": snapshot}
        if session is not None and getattr(session, "launch_mode", "playwright") == "native":
            return {
                "source": "native_running",
                "cookies": [],
                "message": "Profile đang chạy chế độ Native Stealth Mode (0 CDP — không gắn Playwright), nên không đọc cookie trực tiếp lúc đang mở.",
            }
        return {
            "source": "stopped",
            "cookies": [],
            "message": "Hãy mở trình duyệt của profile này trước rồi bấm Đọc Cookies để lấy toàn bộ cookie đang lưu.",
        }


def send_request_via_profile(
    store: ProfileStore,
    sessions: BrowserSessionManager,
    profile_id: str,
    *,
    url: str,
    method: str = "GET",
    headers: dict[str, Any] | None = None,
    body: Any = None,
    include_cookies: bool = True,
    timeout_seconds: float = 30.0,
) -> dict[str, Any]:
    """Send an HTTP(S) request reusing a profile's proxy, UA, and cookies."""
    clean_url = str(url or "").strip()
    if not clean_url.startswith(("http://", "https://")):
        raise ValueError("url phải bắt đầu bằng http:// hoặc https://")

    verb = str(method or "GET").strip().upper()
    if verb not in {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}:
        raise ValueError(f"HTTP method không được hỗ trợ: {verb}")

    profile = store.get_profile(profile_id)
    conn = profile.get("connection", {})
    sw = profile.get("software", {})
    req_headers: dict[str, str] = {}
    if sw.get("custom_ua_enabled") and sw.get("user_agent"):
        req_headers["User-Agent"] = str(sw["user_agent"])
    if isinstance(headers, dict):
        for k, v in headers.items():
            if v is not None:
                req_headers[str(k)] = str(v)

    jar = httpx.Cookies()
    if include_cookies:
        exported = sessions.export_cookies(profile_id)
        for ck in exported.get("cookies") or []:
            name = str(ck.get("name") or "").strip()
            value = str(ck.get("value") or "")
            if not name:
                continue
            domain = str(ck.get("domain") or "").strip()
            path = str(ck.get("path") or "/")
            try:
                jar.set(name, value, domain=domain, path=path)
            except Exception:
                pass

    proxy_url = build_proxy_url(conn)
    socks_relay: LocalSocks5HttpRelay | None = None
    effective_proxy = proxy_url
    if proxy_url and proxy_url.startswith("socks5://"):
        socks_relay = LocalSocks5HttpRelay(
            upstream_host=conn["proxy_host"],
            upstream_port=int(conn["proxy_port"]),
            username=conn.get("proxy_username", ""),
            password=conn.get("proxy_password", ""),
        )
        socks_relay.start()
        effective_proxy = socks_relay.local_http_url

    req_kwargs: dict[str, Any] = {
        "method": verb,
        "url": clean_url,
        "headers": req_headers,
    }
    if body is not None:
        if isinstance(body, (dict, list)):
            req_kwargs["json"] = body
        elif isinstance(body, (bytes, bytearray)):
            req_kwargs["content"] = bytes(body)
        else:
            req_kwargs["content"] = str(body).encode("utf-8")

    t0 = time.perf_counter()
    try:
        client_kwargs: dict[str, Any] = {
            "timeout": max(1.0, float(timeout_seconds or 30.0)),
            "follow_redirects": True,
            "trust_env": False,
            "cookies": jar,
        }
        if effective_proxy:
            client_kwargs["proxy"] = effective_proxy
        with httpx.Client(**client_kwargs) as client:
            resp = client.request(**req_kwargs)
    finally:
        if socks_relay is not None:
            socks_relay.stop()

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    return {
        "status_code": resp.status_code,
        "headers": dict(resp.headers),
        "body": resp.text,
        "time_ms": elapsed_ms,
    }
