"""Built-in anti-bot / fingerprint diagnostic sites, telemetry probe, TLS parser, and scorer."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlparse

from .hardware_compat import (
    OS_LABELS,
    W3C_CHROME_RAM_BUCKETS,
    _detect_gpu_os_mismatch,
    _norm_os_choice,
    audit_profile_hardware,
)
from .models import utc_now_iso

DIAGNOSTIC_TEST_SITES: list[dict[str, Any]] = [
    {
        "id": "browserinsight",
        "name": "BrowserInsight (DevTools & Bot Check)",
        "url": "https://browserinsight.net/vi/",
        "expected": "Không bị cảnh báo DevTools đang mở / Bot",
        "note": "Kiểm tra cả bẫy CDP/console và chênh lệch khung cửa sổ.",
        "default_selected": True,
        "requires_manual": False,
    },
    {
        "id": "browserscan_bot",
        "name": "BrowserScan Bot Detection",
        "url": "https://www.browserscan.net/bot-detection",
        "expected": "Normal (4/4) — WebDriver, CDP, Selenium, Playwright xanh",
        "note": "Không mở F12 trước khi trang tải xong.",
        "default_selected": True,
        "requires_manual": False,
    },
    {
        "id": "deviceandbrowserinfo",
        "name": "DeviceAndBrowserInfo",
        "url": "https://deviceandbrowserinfo.com/are_you_a_bot",
        "expected": "isBot: false · 0 cờ true (isAutomatedWithCDP: false)",
        "note": "Tuyệt đối không mở DevTools trước khi load.",
        "default_selected": True,
        "requires_manual": False,
    },
    {
        "id": "incolumitas",
        "name": "bot.incolumitas.com",
        "url": "https://bot.incolumitas.com/",
        "expected": "0 fails / PASS",
        "note": "Chờ vài giây và rê chuột nhẹ để hoàn tất chấm điểm hành vi.",
        "default_selected": True,
        "requires_manual": False,
    },
    {
        "id": "fingerprintjs",
        "name": "FingerprintJS Bot Detection",
        "url": "https://demo.fingerprint.com/playground",
        "expected": "Bot Detection: Not Detected",
        "note": "Kiểm tra thêm mục Incognito / Tampering.",
        "default_selected": True,
        "requires_manual": False,
    },
    {
        "id": "browserleaks_tls",
        "name": "BrowserLeaks TLS & HTTP/2",
        "url": "https://browserleaks.com/tls",
        "expected": "TLS/HTTP2 khớp đúng Chrome hoặc Firefox, không Mismatch",
        "note": "Nếu lệch, thử tắt proxy để kiểm tra MITM.",
        "default_selected": True,
        "requires_manual": False,
    },
    {
        "id": "recaptcha_v3",
        "name": "reCAPTCHA v3 Score",
        "url": "https://antcpt.com/score_detector/",
        "expected": "Điểm 0.7 – 0.9 (tùy độ sạch IP)",
        "note": "Thao tác thủ công trên cửa sổ trình duyệt.",
        "default_selected": False,
        "requires_manual": True,
    },
    {
        "id": "turnstile",
        "name": "Cloudflare Turnstile",
        "url": "https://2captcha.com/demo/cloudflare-turnstile",
        "expected": "Tự qua hoặc qua sau 1 click thủ công",
        "note": "Thao tác thủ công trên cửa sổ trình duyệt (không tự giải).",
        "default_selected": False,
        "requires_manual": True,
    },
    {
        "id": "sannysoft",
        "name": "Sannysoft Bot Test",
        "url": "https://bot.sannysoft.com/",
        "expected": "Toàn bộ dòng quan trọng đều xanh",
        "note": "Kiểm tra nhanh WebDriver, Chrome object, Plugins, WebGL.",
        "default_selected": False,
        "requires_manual": False,
    },
]

_SITE_BY_ID = {site["id"]: site for site in DIAGNOSTIC_TEST_SITES}

TLS_PROBE_URLS: tuple[str, ...] = (
    "https://tls.browserleaks.com/json",
    "https://tls.peet.ws/api/all",
)

COLLECT_BROWSER_TELEMETRY_JS = """() => {
  const isNativeFn = (fn) => {
    try {
      return typeof fn === 'function' && /\\[native code\\]/.test(Function.prototype.toString.call(fn));
    } catch (_) {
      return false;
    }
  };
  let pluginNames = [];
  let pluginsLength = 0;
  try {
    pluginsLength = navigator.plugins ? navigator.plugins.length : 0;
    for (let i = 0; i < Math.min(pluginsLength, 10); i++) {
      pluginNames.push(String(navigator.plugins[i].name || ''));
    }
  } catch (_) {}

  let mimeTypesLength = 0;
  try {
    mimeTypesLength = navigator.mimeTypes ? navigator.mimeTypes.length : 0;
  } catch (_) {}

  let webglVendor = '';
  let webglRenderer = '';
  let webglBlocked = false;
  let webglGetParamNative = true;
  try {
    const canvas = document.createElement('canvas');
    const gl = canvas.getContext('webgl') || canvas.getContext('experimental-webgl') || canvas.getContext('webgl2');
    if (!gl) {
      webglBlocked = true;
    } else {
      if (typeof WebGLRenderingContext !== 'undefined' && WebGLRenderingContext.prototype.getParameter) {
        webglGetParamNative = isNativeFn(WebGLRenderingContext.prototype.getParameter);
      }
      const dbg = gl.getExtension('WEBGL_debug_renderer_info');
      if (dbg) {
        webglVendor = String(gl.getParameter(dbg.UNMASKED_VENDOR_WEBGL) || '');
        webglRenderer = String(gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) || '');
      }
      if (!webglVendor) webglVendor = String(gl.getParameter(gl.VENDOR) || '');
      if (!webglRenderer) webglRenderer = String(gl.getParameter(gl.RENDERER) || '');
    }
  } catch (_) {
    webglBlocked = true;
  }

  let canvasToDataUrlNative = true;
  try {
    canvasToDataUrlNative = isNativeFn(HTMLCanvasElement.prototype.toDataURL);
  } catch (_) {}

  let deviceMemoryNative = true;
  try {
    const desc = Object.getOwnPropertyDescriptor(Navigator.prototype, 'deviceMemory');
    if (desc && typeof desc.get === 'function') {
      deviceMemoryNative = isNativeFn(desc.get);
    }
  } catch (_) {}

  let timezone = '';
  try {
    timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || '';
  } catch (_) {}

  let windowChromeType = 'undefined';
  try {
    windowChromeType = typeof window.chrome;
  } catch (_) {}

  return {
    webdriver: Boolean(navigator.webdriver),
    pluginsLength,
    pluginNames,
    mimeTypesLength,
    windowChromeType,
    userAgent: String(navigator.userAgent || ''),
    platform: String(navigator.platform || ''),
    language: String(navigator.language || ''),
    languages: Array.isArray(navigator.languages) ? navigator.languages.map(String) : [],
    hardwareConcurrency: typeof navigator.hardwareConcurrency === 'number' ? navigator.hardwareConcurrency : null,
    deviceMemory: typeof navigator.deviceMemory === 'number' ? navigator.deviceMemory : null,
    maxTouchPoints: typeof navigator.maxTouchPoints === 'number' ? navigator.maxTouchPoints : null,
    screenWidth: window.screen ? Number(window.screen.width) : null,
    screenHeight: window.screen ? Number(window.screen.height) : null,
    outerWidth: Number(window.outerWidth || 0),
    outerHeight: Number(window.outerHeight || 0),
    devicePixelRatio: Number(window.devicePixelRatio || 1),
    timezone,
    webglVendor,
    webglRenderer,
    webglBlocked,
    canvasToDataUrlNative,
    webglGetParamNative,
    deviceMemoryNative,
  };
}"""

_HOST_LIKE_RE = re.compile(r"^[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?::\d+)?(?:/.*)?$")


def parse_tls_probe_response(raw_text: str, source_url: str) -> dict[str, Any]:
    """Parse JSON returned by tls.browserleaks.com/json or tls.peet.ws/api/all."""
    text = str(raw_text or "").strip()
    if not text:
        return {"ok": False, "source": source_url, "error": "Phản hồi TLS rỗng"}

    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return {"ok": False, "source": source_url, "error": "Không tìm thấy JSON hợp lệ trong phản hồi TLS"}

    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        return {"ok": False, "source": source_url, "error": f"Lỗi đọc JSON TLS: {exc}"}

    if not isinstance(data, dict):
        return {"ok": False, "source": source_url, "error": "JSON TLS không phải object"}

    tls_obj = data.get("tls") if isinstance(data.get("tls"), dict) else {}
    h2_obj = data.get("http2") if isinstance(data.get("http2"), dict) else {}

    ja3_hash = str(data.get("ja3_hash") or tls_obj.get("ja3_hash") or "").strip()
    ja3n_hash = str(data.get("ja3n_hash") or tls_obj.get("ja3n_hash") or "").strip()
    ja4 = str(data.get("ja4") or tls_obj.get("ja4") or "").strip()
    akamai = str(
        data.get("akamai_hash")
        or h2_obj.get("akamai_fingerprint_hash")
        or h2_obj.get("akamai_fingerprint")
        or ""
    ).strip()
    tls_version = str(data.get("tls_version") or tls_obj.get("tls_version_negotiated") or "").strip()
    ip_addr = str(data.get("ip") or "").strip()
    user_agent = str(data.get("user_agent") or "").strip()

    if not (ja3_hash or ja3n_hash or ja4 or akamai):
        return {"ok": False, "source": source_url, "error": "Dữ liệu TLS thiếu chữ ký JA3/JA4/Akamai"}

    return {
        "ok": True,
        "source": source_url,
        "ip": ip_addr,
        "tls_version": tls_version,
        "ja3_hash": ja3_hash,
        "ja3n_hash": ja3n_hash,
        "ja4": ja4,
        "akamai": akamai,
        "user_agent": user_agent,
    }


def resolve_test_site_urls(
    site_ids: list[str] | None = None,
    extra_urls: list[str] | None = None,
) -> list[dict[str, str]]:
    """Resolve curated test site IDs and optional custom HTTP(S) URLs (deduped, capped at 10)."""
    resolved: list[dict[str, str]] = []
    seen: set[str] = set()

    for raw_id in site_ids or []:
        sid = str(raw_id or "").strip()
        if not sid:
            continue
        site = _SITE_BY_ID.get(sid)
        if site is None:
            raise ValueError(f"Không tìm thấy trang kiểm tra: {sid}")
        if site["url"] not in seen:
            seen.add(site["url"])
            resolved.append({"id": site["id"], "name": site["name"], "url": site["url"]})

    for raw_url in extra_urls or []:
        cleaned = str(raw_url or "").strip()
        if not cleaned:
            continue
        if "://" not in cleaned:
            if ":" in cleaned and not _HOST_LIKE_RE.match(cleaned):
                raise ValueError(f"URL không hợp lệ hoặc không được hỗ trợ: {cleaned}")
            if not _HOST_LIKE_RE.match(cleaned):
                raise ValueError(f"URL không hợp lệ: {cleaned}")
            cleaned = f"https://{cleaned}"
        parsed = urlparse(cleaned)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Chỉ hỗ trợ URL http:// hoặc https://: {cleaned}")
        if cleaned not in seen:
            seen.add(cleaned)
            resolved.append({"id": "custom", "name": parsed.netloc, "url": cleaned})

    if not resolved:
        raise ValueError("Hãy chọn ít nhất 1 trang kiểm tra hoặc nhập URL hợp lệ")
    if len(resolved) > 10:
        resolved = resolved[:10]
    return resolved


def evaluate_diagnostics_report(
    profile: dict[str, Any],
    telemetry: dict[str, Any],
    *,
    tls_info: dict[str, Any] | None = None,
    chrome_version: str | None = None,
    supports_memory_flag: bool | None = None,
) -> dict[str, Any]:
    """Score live in-browser telemetry, hardware config audit, and optional TLS fingerprint."""
    hw = profile.get("hardware") if isinstance(profile.get("hardware"), dict) else {}
    sw = profile.get("software") if isinstance(profile.get("software"), dict) else {}
    browser = str(sw.get("browser") or "chrome").strip().lower()
    if browser not in ("chrome", "firefox"):
        browser = "chrome"
    os_choice = _norm_os_choice(sw.get("os"))

    checks: list[dict[str, Any]] = []

    def _add(
        cid: str,
        label: str,
        status: str,
        value: str,
        expected: str,
        detail: str,
        weight: int,
    ) -> None:
        checks.append(
            {
                "id": cid,
                "label": label,
                "status": status,
                "value": value,
                "expected": expected,
                "detail": detail,
                "weight": weight,
            }
        )

    # 1. navigator.webdriver
    wd = bool(telemetry.get("webdriver"))
    _add(
        "navigator_webdriver",
        "navigator.webdriver",
        "fail" if wd else "pass",
        "true" if wd else "false",
        "false",
        "Đã vá sạch cờ tự động hóa webdriver." if not wd else "Phát hiện navigator.webdriver = true (bị nghi bot ngay).",
        18,
    )

    # 2. navigator.plugins.length
    plugins_len = int(telemetry.get("pluginsLength") or 0)
    if browser == "chrome":
        plug_status = "pass" if plugins_len >= 1 else "fail"
        plug_exp = ">= 1 (Chrome thật thường 5)"
        plug_detail = (
            f"Trả về {plugins_len} plugin hợp lệ."
            if plug_status == "pass"
            else "plugins.length = 0 là dấu hiệu đặc trưng của headless/bot."
        )
    else:
        plug_status = "pass"
        plug_exp = ">= 0 (Firefox)"
        plug_detail = f"Firefox trả về {plugins_len} plugin (bình thường)."
    _add("navigator_plugins", "navigator.plugins.length", plug_status, str(plugins_len), plug_exp, plug_detail, 12)

    # 3. window.chrome
    chrome_type = str(telemetry.get("windowChromeType") or "undefined")
    if browser == "chrome":
        wc_status = "pass" if chrome_type == "object" else "fail"
        wc_exp = "object"
        wc_detail = (
            "Đối tượng window.chrome tồn tại giống Chrome thật."
            if wc_status == "pass"
            else "Thiếu window.chrome trên trình duyệt nhân Chrome."
        )
    else:
        wc_status = "pass" if chrome_type == "undefined" else "warn"
        wc_exp = "undefined (Firefox)"
        wc_detail = (
            "Firefox không có window.chrome (bình thường)."
            if wc_status == "pass"
            else f"Bất thường: window.chrome trả về '{chrome_type}' trên Firefox."
        )
    _add("window_chrome", "window.chrome", wc_status, chrome_type, wc_exp, wc_detail, 10)

    # 4. User-Agent & headless leak
    ua = str(telemetry.get("userAgent") or "").strip()
    ua_l = ua.lower()
    ua_leak = any(tok in ua_l for tok in ("headlesschrome", "headless", "playwright"))
    ua_os_err = False
    ua_br_err = False
    if ua:
        if os_choice == "windows" and "windows nt" not in ua_l:
            ua_os_err = True
        elif os_choice in ("macos_arm", "macos_intel") and ("mac os x" not in ua_l and "macintosh" not in ua_l):
            ua_os_err = True
        elif os_choice == "linux" and ("linux" not in ua_l or "android" in ua_l):
            ua_os_err = True
        elif os_choice == "android" and "android" not in ua_l:
            ua_os_err = True

        if browser == "chrome" and "firefox/" in ua_l:
            ua_br_err = True
        elif browser == "firefox" and any(tok in ua_l for tok in ("chrome/", "crios/", "edg/", "opr/")):
            ua_br_err = True

    if not ua or ua_leak:
        ua_status = "fail"
        ua_detail = "Thiếu User-Agent." if not ua else "User-Agent lộ chuỗi HeadlessChrome/Playwright!"
    elif ua_os_err or ua_br_err:
        ua_status = "warn"
        ua_detail = f"User-Agent không khớp hoàn toàn với {OS_LABELS[os_choice]} / {browser}."
    else:
        ua_status = "pass"
        ua_detail = f"Không lộ headless, khớp {OS_LABELS[os_choice]} / {browser}."
    _add(
        "user_agent_leak",
        "User-Agent / Headless Leak",
        ua_status,
        ua[:85] + ("…" if len(ua) > 85 else "") if ua else "(rỗng)",
        f"{browser.capitalize()} · {OS_LABELS[os_choice]} (không Headless)",
        ua_detail,
        14,
    )

    # 5. Live hardwareConcurrency
    live_cores = telemetry.get("hardwareConcurrency")
    cfg_cores = hw.get("hardware_concurrency")
    if live_cores is None:
        cpu_status = "warn"
        cpu_detail = "Trình duyệt không trả về navigator.hardwareConcurrency."
        cpu_val = "null"
    else:
        ci = int(live_cores)
        cpu_val = f"{ci} cores"
        if ci > 64 or (ci > 1 and ci % 2 != 0):
            cpu_status = "fail"
            cpu_detail = f"CPU {ci} nhân bất thường (>64 hoặc số lẻ)."
        elif ci > 32:
            cpu_status = "warn"
            cpu_detail = f"CPU {ci} nhân thuộc phân khúc máy chủ, hiếm trên PC cá nhân."
        elif cfg_cores and int(cfg_cores) != ci:
            cpu_status = "warn"
            cpu_detail = f"Thực tế {ci} nhân khác cấu hình đã đặt ({cfg_cores} nhân)."
        else:
            cpu_status = "pass"
            cpu_detail = "Số luồng CPU hợp lý và khớp cấu hình."
    _add(
        "hardware_concurrency",
        "CPU (hardwareConcurrency)",
        cpu_status,
        cpu_val,
        f"Chẵn, 2–32 cores{f' (đặt {cfg_cores})' if cfg_cores else ''}",
        cpu_detail,
        10,
    )

    # 6. Live deviceMemory
    live_ram = telemetry.get("deviceMemory")
    if browser == "firefox":
        if live_ram is None:
            ram_status = "pass"
            ram_val = "undefined (Firefox chuẩn)"
            ram_detail = "Firefox không triển khai navigator.deviceMemory (đúng chuẩn)."
        else:
            ram_status = "warn"
            ram_val = f"{live_ram} GB"
            ram_detail = "Bất thường: Firefox thật không trả về navigator.deviceMemory."
        ram_exp = "undefined (Firefox)"
    else:
        ram_exp = "1 / 2 / 4 / 8 GB (chuẩn W3C)"
        if live_ram is None:
            ram_status = "warn"
            ram_val = "undefined"
            ram_detail = "Không đọc được navigator.deviceMemory trên Chrome."
        else:
            ram_val = f"{live_ram} GB"
            if live_ram > 8 or (live_ram >= 1 and int(live_ram) not in W3C_CHROME_RAM_BUCKETS) or (
                float(live_ram) < 1 and float(live_ram) not in (0.25, 0.5)
            ):
                ram_status = "fail"
                ram_detail = f"RAM {live_ram} GB vượt giới hạn 8 GB hoặc không đúng bucket W3C."
            elif os_choice != "android" and float(live_ram) < 1:
                ram_status = "warn"
                ram_detail = f"RAM {live_ram} GB quá thấp cho thiết bị desktop."
            else:
                ram_status = "pass"
                ram_detail = "Nằm đúng chuẩn W3C/Chrome (tối đa 8 GB)."
    _add("device_memory", "RAM (deviceMemory)", ram_status, ram_val, ram_exp, ram_detail, 10)

    # 7. WebGL Vendor / Renderer
    gl_vendor = str(telemetry.get("webglVendor") or "").strip()
    gl_renderer = str(telemetry.get("webglRenderer") or "").strip()
    gl_blocked = bool(telemetry.get("webglBlocked"))
    wmeta_mode = str(hw.get("webgl_metadata_mode") or "masked").lower()
    if wmeta_mode == "block":
        gl_status = "pass" if gl_blocked else "warn"
        gl_val = "Blocked" if gl_blocked else (gl_renderer or "Available")
        gl_exp = "Blocked"
        gl_detail = "WebGL đã bị chặn theo cấu hình." if gl_blocked else "Cấu hình đặt Block nhưng WebGL vẫn mở."
    elif gl_blocked or not gl_renderer:
        gl_status = "warn"
        gl_val = "Blocked / rỗng"
        gl_exp = f"GPU thật phù hợp {OS_LABELS[os_choice]}"
        gl_detail = "WebGL bị chặn hoặc không đọc được renderer."
    else:
        gl_l = gl_renderer.lower()
        sw_render = any(tok in gl_l for tok in ("swiftshader", "llvmpipe", "basic render driver"))
        os_mismatch = _detect_gpu_os_mismatch(
            os_choice,
            gl_vendor,
            gl_renderer,
            browser=browser,
            chrome_version=chrome_version,
        )
        if sw_render:
            gl_status = "fail"
            gl_detail = "Phát hiện renderer phần mềm (SwiftShader/llvmpipe/Basic Render) — dấu hiệu VM/bot!"
        elif os_mismatch:
            gl_status = "fail"
            gl_detail = os_mismatch
        else:
            gl_status = "pass"
            gl_detail = "GPU phần cứng hợp lệ và khớp hệ điều hành."
        gl_val = gl_renderer[:72] + ("…" if len(gl_renderer) > 72 else "")
        gl_exp = f"GPU phần cứng {OS_LABELS[os_choice]}"
    _add("webgl_renderer", "WebGL GPU Renderer", gl_status, gl_val, gl_exp, gl_detail, 10)

    # 8. [native code] prototype integrity
    c_nat = bool(telemetry.get("canvasToDataUrlNative", True))
    g_nat = bool(telemetry.get("webglGetParamNative", True))
    m_nat = bool(telemetry.get("deviceMemoryNative", True))
    tampered: list[str] = []
    if not c_nat:
        tampered.append("canvas.toDataURL")
    if not g_nat:
        tampered.append("webgl.getParameter")
    if not m_nat:
        tampered.append("navigator.deviceMemory")
    _add(
        "native_code_integrity",
        "Toàn vẹn [native code]",
        "warn" if tampered else "pass",
        f"Bị ghi đè: {', '.join(tampered)}" if tampered else "Pure Native (3/3)",
        "Không bị JS Override",
        (
            "Phát hiện prototype bị ghi đè bằng JS — hãy tắt JS Fallback nếu muốn chạy Pure C++."
            if tampered
            else "Các hàm Canvas, WebGL và deviceMemory đều giữ nguyên [native code]."
        ),
        8,
    )

    # 9. Static hardware/RAM config audit
    hw_audit = audit_profile_hardware(
        profile,
        chrome_version=chrome_version,
        supports_memory_flag=supports_memory_flag,
    )
    hw_st = "pass" if hw_audit["ok"] else ("fail" if hw_audit["level"] == "error" else "warn")
    hw_detail = (
        "Toàn bộ cấu hình phần cứng/RAM/màn hình/UA đồng bộ."
        if hw_audit["ok"]
        else "; ".join(i["title"] for i in hw_audit["issues"][:3])
    )
    _add(
        "config_hardware_audit",
        "Độ khớp cấu hình phần cứng & RAM",
        hw_st,
        f"{hw_audit['score']}/100 ({hw_audit['error_count']} lỗi · {hw_audit['warning_count']} cảnh báo)",
        "100/100",
        hw_detail,
        8,
    )

    # 10. Info line: live screen, timezone, language
    scr_w = telemetry.get("screenWidth")
    scr_h = telemetry.get("screenHeight")
    dpr = telemetry.get("devicePixelRatio")
    tz = str(telemetry.get("timezone") or "-")
    lang = str(telemetry.get("language") or "-")
    _add(
        "screen_tz_locale",
        "Màn hình · Múi giờ · Ngôn ngữ",
        "info",
        f"{scr_w}×{scr_h} (DPR {dpr}) · {tz} · {lang}",
        "Khớp IP / Proxy",
        "Đối chiếu múi giờ & ngôn ngữ thực tế với IP proxy khi truy cập site kiểm tra.",
        0,
    )

    # 11. Optional TLS fingerprint check
    if tls_info is not None:
        if tls_info.get("ok"):
            ja4_s = str(tls_info.get("ja4") or "-")
            ja3n_s = str(tls_info.get("ja3n_hash") or tls_info.get("ja3_hash") or "-")
            _add(
                "tls_fingerprint",
                "TLS Fingerprint (JA3N / JA4 / Akamai)",
                "pass",
                f"JA4: {ja4_s[:28]} · JA3N: {ja3n_s[:16]}…",
                "Khớp trình duyệt thật (kiểm tra đối chiếu thêm)",
                f"IP: {tls_info.get('ip') or '-'} · TLS: {tls_info.get('tls_version') or '-'} ({tls_info.get('source')})",
                10,
            )
        else:
            _add(
                "tls_fingerprint",
                "TLS Fingerprint (JA3N / JA4 / Akamai)",
                "warn",
                "Không lấy được dữ liệu TLS",
                "Đọc thành công JA3N / JA4 / Akamai",
                str(tls_info.get("error") or "Kiểm tra kết nối mạng / proxy."),
                10,
            )

    score = 100.0
    for chk in checks:
        w = float(chk["weight"])
        if chk["status"] == "fail":
            score -= w
        elif chk["status"] == "warn":
            score -= w / 2.0
    overall_score = max(0, min(100, int(round(score))))

    pass_count = sum(1 for c in checks if c["status"] == "pass")
    warn_count = sum(1 for c in checks if c["status"] == "warn")
    fail_count = sum(1 for c in checks if c["status"] == "fail")
    info_count = sum(1 for c in checks if c["status"] == "info")

    if fail_count > 0:
        overall_status = "fail"
    elif warn_count > 0:
        overall_status = "warn"
    else:
        overall_status = "pass"

    return {
        "overall_score": overall_score,
        "overall_status": overall_status,
        "summary": {
            "pass": pass_count,
            "warn": warn_count,
            "fail": fail_count,
            "info": info_count,
        },
        "checks": checks,
        "hardware_audit": hw_audit,
        "telemetry": telemetry,
        "tls": tls_info,
        "checked_at": utc_now_iso(),
    }


def evaluate_native_chrome_diagnostics(
    profile: dict[str, Any],
    launch_args: list[str],
    *,
    process_id: int = 0,
    window_rect: tuple[int, int, int, int] | None = None,
    client_rect: tuple[int, int, int, int] | None = None,
    chrome_version: str | None = None,
    supports_memory_flag: bool | None = None,
) -> dict[str, Any]:
    """Evaluate a Native Direct Chrome (0-CDP) session without attaching Playwright/CDP."""
    args_list = [str(a) for a in (launch_args or [])]
    checks: list[dict[str, Any]] = []

    def _add(
        cid: str,
        label: str,
        status: str,
        value: str,
        expected: str,
        detail: str,
        weight: int,
    ) -> None:
        checks.append(
            {
                "id": cid,
                "label": label,
                "status": status,
                "value": value,
                "expected": expected,
                "detail": detail,
                "weight": weight,
            }
        )

    # 1. Zero CDP / DevTools pipe attached
    has_pipe = any(a == "--remote-debugging-pipe" or a.startswith("--remote-debugging-pipe=") for a in args_list)
    _add(
        "cdp_devtools_stealth",
        "CDP / DevTools Attachment",
        "fail" if has_pipe else "pass",
        "Đang gắn --remote-debugging-pipe" if has_pipe else "Native Chrome (0 CDP · Không gắn Playwright)",
        "Không gắn --remote-debugging-pipe",
        (
            "Phát hiện --remote-debugging-pipe đang bật — dễ dính cảnh báo DevTools/CDP."
            if has_pipe
            else "Khởi chạy trực tiếp chrome.exe giống GPM, không bật Runtime.enable hay CDP."
        ),
        25,
    )

    # 2. Automation switch absent
    has_auto = any(a == "--enable-automation" for a in args_list)
    _add(
        "automation_flag",
        "Cờ --enable-automation",
        "fail" if has_auto else "pass",
        "Có (--enable-automation)" if has_auto else "Không có",
        "Không có",
        "Cờ tự động hóa đã bị loại bỏ hoàn toàn." if not has_auto else "Phát hiện cờ --enable-automation.",
        15,
    )

    # 3. Window geometry coherence (outer vs inner gap < 160px)
    geom_status = "pass"
    geom_val = "Chưa đo trực tiếp HWND"
    geom_detail = "Đang dùng cờ cửa sổ chuẩn."
    if window_rect and client_rect and len(window_rect) == 4 and len(client_rect) == 4:
        outer_w = int(window_rect[2]) - int(window_rect[0])
        outer_h = int(window_rect[3]) - int(window_rect[1])
        inner_w = int(client_rect[2]) - int(client_rect[0])
        inner_h = int(client_rect[3]) - int(client_rect[1])
        dw = max(0, outer_w - inner_w)
        dh = max(0, outer_h - inner_h)
        geom_val = f"ΔW={dw}px · ΔH={dh}px ({outer_w}×{outer_h} / {inner_w}×{inner_h})"
        if dw >= 160 or dh >= 160:
            geom_status = "fail"
            geom_detail = f"Chênh lệch khung cửa sổ (ΔW={dw}px, ΔH={dh}px) >= 160px — dễ kích hoạt cảnh báo DevTools!"
        else:
            geom_status = "pass"
            geom_detail = f"ΔW={dw}px · ΔH={dh}px (< 160px, chuẩn Chrome thật)."
    else:
        has_win = any(a == "--start-maximized" or a.startswith("--window-size=") for a in args_list)
        if has_win:
            geom_val = "--start-maximized" if "--start-maximized" in args_list else next(
                (a for a in args_list if a.startswith("--window-size=")), "default"
            )
            geom_status = "pass"
            geom_detail = "Cửa sổ được giới hạn theo vùng làm việc DPI logic của màn hình."
        else:
            geom_status = "warn"
            geom_detail = "Không xác định được cờ kích thước cửa sổ."
    _add(
        "window_geometry",
        "Hình học cửa sổ (outer − inner)",
        geom_status,
        geom_val,
        "ΔW < 160px & ΔH < 160px",
        geom_detail,
        20,
    )

    # 4. Source-level C++ fingerprint flags
    has_fp = any(a.startswith("--fingerprint=") for a in args_list)
    has_plat = any(a.startswith("--fingerprint-platform=") for a in args_list)
    has_brand = any(a.startswith("--fingerprint-brand=") for a in args_list)
    missing_flags = [name for ok, name in ((has_fp, "seed"), (has_plat, "platform"), (has_brand, "brand")) if not ok]
    _add(
        "cpp_fingerprint_flags",
        "Cờ vân tay C++ (Fingerprint-Chromium)",
        "warn" if missing_flags else "pass",
        f"Thiếu: {', '.join(missing_flags)}" if missing_flags else "Đầy đủ (seed · platform · brand)",
        "Đầy đủ (seed · platform · brand)",
        (
            "Đã nạp đủ cờ vân tay tầng C++."
            if not missing_flags
            else f"Thiếu một số cờ vân tay C++: {', '.join(missing_flags)}."
        ),
        15,
    )

    # 5. Static hardware/RAM config audit
    hw_audit = audit_profile_hardware(
        profile,
        chrome_version=chrome_version,
        supports_memory_flag=supports_memory_flag,
    )
    hw_st = "pass" if hw_audit["ok"] else ("fail" if hw_audit["level"] == "error" else "warn")
    hw_detail = (
        "Toàn bộ cấu hình phần cứng/RAM/màn hình/UA đồng bộ."
        if hw_audit["ok"]
        else "; ".join(i["title"] for i in hw_audit["issues"][:3])
    )
    _add(
        "config_hardware_audit",
        "Độ khớp cấu hình phần cứng & RAM",
        hw_st,
        f"{hw_audit['score']}/100 ({hw_audit['error_count']} lỗi · {hw_audit['warning_count']} cảnh báo)",
        "100/100",
        hw_detail,
        25,
    )

    # 6. Info note: no JS/CDP injection on live page
    _add(
        "native_tls_note",
        "Kiểm tra thực tế & TLS",
        "info",
        f"PID {process_id or '-'} · Native 0-CDP",
        "Mở trang test trực tiếp để xác minh",
        (
            "Vì Chrome đang chạy Native 0-CDP (không gắn Playwright nên không chèn probe vào tab), "
            "hãy bấm '🚀 Mở các trang đã chọn' (BrowserInsight, BrowserScan, DeviceAndBrowserInfo, BrowserLeaks TLS) "
            "ngay trong cửa sổ đang mở để xem kết quả thực tế."
        ),
        0,
    )

    score = 100.0
    for chk in checks:
        w = float(chk["weight"])
        if chk["status"] == "fail":
            score -= w
        elif chk["status"] == "warn":
            score -= w / 2.0
    overall_score = max(0, min(100, int(round(score))))

    pass_count = sum(1 for c in checks if c["status"] == "pass")
    warn_count = sum(1 for c in checks if c["status"] == "warn")
    fail_count = sum(1 for c in checks if c["status"] == "fail")
    info_count = sum(1 for c in checks if c["status"] == "info")

    if fail_count > 0:
        overall_status = "fail"
    elif warn_count > 0:
        overall_status = "warn"
    else:
        overall_status = "pass"

    return {
        "overall_score": overall_score,
        "overall_status": overall_status,
        "summary": {
            "pass": pass_count,
            "warn": warn_count,
            "fail": fail_count,
            "info": info_count,
        },
        "checks": checks,
        "hardware_audit": hw_audit,
        "telemetry": {},
        "tls": None,
        "launch_mode": "native",
        "checked_at": utc_now_iso(),
    }
