"""Dual-engine (Camoufox + Fingerprint-Chromium) manager and session runner."""

from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import json
import logging
import queue
import re
import shlex
import socket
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
        return list_available_gpus(normalize_os_for_engine(os_name))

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
    try:
        from camoufox.display import largest_display

        disp = largest_display()
        if disp is not None:
            return (int(disp.width), int(disp.height))
    except Exception:
        pass
    return None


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
    provider = data.get("default_search_provider_data", {}).get("mirrored_template_url_data", {})
    has_guid = bool(data.get("default_search_provider", {}).get("guid"))
    return bool(has_guid and str(provider.get("keyword") or "").lower() == keyword.lower())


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
    if not (hasattr(primary_page, "get_by_role") and hasattr(primary_page, "locator")):
        return False

    try:
        primary_page.goto("chrome://settings/searchEngines", wait_until="domcontentloaded", timeout=8000)
        primary_page.wait_for_timeout(350)
        status = primary_page.evaluate(
            """async (kw) => {
              const {sendWithPromise} = await import('chrome://resources/js/cr.js');
              const list = await sendWithPromise('getSearchEnginesList');
              const all = [...(list.defaults || []), ...(list.others || [])];
              const hit = all.find(x => (x.keyword || '').toLowerCase() === kw.toLowerCase());
              return { exists: Boolean(hit), isDefault: Boolean(hit && hit.default) };
            }""",
            spec["keyword"],
        )
        if status.get("isDefault"):
            return True
        if not status.get("exists"):
            primary_page.get_by_role("button", name="Add").click(timeout=3000)
            inputs = primary_page.locator("settings-search-engine-edit-dialog input")
            inputs.nth(0).fill(spec["name"])
            inputs.nth(1).fill(spec["keyword"])
            inputs.nth(2).fill(spec["url"])
            primary_page.locator(
                "settings-search-engine-edit-dialog cr-button#actionButton, "
                "settings-search-engine-edit-dialog button#actionButton"
            ).first.click(timeout=2500)
            primary_page.wait_for_timeout(250)

        entry = primary_page.locator("settings-search-engine-entry").filter(has_text=spec["keyword"]).first
        entry.locator("cr-icon-button#moreActions, button#moreActions, cr-icon-button").last.click(timeout=2500)
        primary_page.get_by_role("menuitem", name="Make default").click(timeout=2500)
        primary_page.wait_for_timeout(250)
        return True
    except Exception as exc:
        logger.warning("Could not apply Chrome search engine '%s': %s", key, exc)
        return False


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

    def _run(self) -> None:
        from playwright.sync_api import sync_playwright

        t0 = time.perf_counter()
        pw = None
        context = None
        socks_relay: LocalSocks5HttpRelay | None = None
        closed_by_browser = threading.Event()

        sw = self.profile.get("software", {})
        conn = self.profile.get("connection", {})
        quick = self.profile.get("quick", {})
        browser_type = (sw.get("browser") or "chrome").lower()
        tab_mode = quick.get("tab_mode", "single_initial")
        bdir = str(self.store.browser_data_dir(self.profile_id))

        try:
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
                    if new_pg is not primary_page:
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

    def import_cookies(self, profile_id: str, raw_text: str) -> dict[str, Any]:
        cookies = parse_cookies_input(raw_text)
        with self._lock:
            session = self._sessions.get(profile_id)
        if session is not None:
            count = session.send_command("import_cookies", payload=cookies, timeout=15.0)
            return {"mode": "live", "count": count}
        self.store.save_pending_cookies(profile_id, cookies)
        return {"mode": "pending", "count": len(cookies)}

    def export_cookies(self, profile_id: str) -> dict[str, Any]:
        with self._lock:
            session = self._sessions.get(profile_id)
        if session is not None:
            cookies = session.send_command("export_cookies", timeout=15.0)
            return {"source": "live", "cookies": cookies}
        pending = self.store.load_pending_cookies(profile_id)
        if pending:
            return {"source": "pending", "cookies": pending}
        snapshot = self.store.load_cookies_snapshot(profile_id)
        if snapshot:
            return {"source": "snapshot", "cookies": snapshot}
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
