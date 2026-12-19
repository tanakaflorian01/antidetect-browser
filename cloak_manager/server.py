"""Local HTTP REST API and static frontend server (pure Python stdlib)."""

from __future__ import annotations

import json
import mimetypes
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .chromium_mgr import find_installed_chromium
from .camou_compat import check_camoufox_installed
from .cookies import format_cookies_netscape
from .diagnostics import DIAGNOSTIC_TEST_SITES, resolve_test_site_urls
from .hardware_compat import (
    audit_profile_hardware,
    list_hardware_presets,
    recommend_hardware_for_profile,
)
from .local_api import (
    API_SENDER,
    handle_local_api_v1_request,
    op_browser_versions,
    op_request_profile,
)
from .launcher import BrowserSessionManager, EngineManager
from .mcp_server import handle_mcp_request, is_loopback_ip
from .models import generate_seed
from .os_actions import (
    create_desktop_shortcut,
    open_folder_in_explorer,
    pick_folder_dialog,
)
from .proxy_utils import check_proxy, parse_proxy_string
from .storage import (
    GatewayConfigStore,
    ProfileNotFoundError,
    ProfileStore,
    ResourceNotFoundError,
    WorkspaceConfigStore,
)


class AppContext:
    """Shared application state injected into HTTP handlers."""

    def __init__(
        self,
        data_dir: str | Path,
        static_dir: str | Path,
        *,
        workspace_config_file: str | Path | None = None,
        gateway_config_file: str | Path | None = None,
    ) -> None:
        self.root_data_dir = Path(data_dir).resolve()
        self.workspace_cfg = (
            WorkspaceConfigStore(workspace_config_file, data_dir)
            if workspace_config_file is not None
            else None
        )
        initial_dir = (
            self.workspace_cfg.load()["project_dir"]
            if self.workspace_cfg is not None
            else str(self.root_data_dir)
        )
        self.store = ProfileStore(initial_dir)
        gw_path = (
            Path(gateway_config_file).resolve()
            if gateway_config_file is not None
            else (self.root_data_dir / "gateway.json")
        )
        self.gateway_store = GatewayConfigStore(gw_path)
        self.engine = EngineManager()
        self.sessions = BrowserSessionManager(self.store, self.engine)
        self.static_dir = Path(static_dir).resolve()
        self.app_script = self.static_dir.parent / "app.py"
        self.active_port: int = 0
        self.bind_host: str = "127.0.0.1"
        self.bind_allow_remote: bool = bool(self.gateway_store.load().get("allow_remote", False))

    def workspace_info(self) -> dict[str, Any]:
        profiles = self.store.list_profiles()
        recent = (
            self.workspace_cfg.load()["recent_projects"]
            if self.workspace_cfg is not None
            else [str(self.store.data_dir)]
        )
        return {
            "project_dir": str(self.store.data_dir),
            "recent_projects": recent,
            "profiles_count": len(profiles),
        }

    def switch_project_dir(self, new_dir: str | Path, *, force_stop: bool = False) -> dict[str, Any]:
        running = self.sessions.list_running()
        if running:
            if not force_stop:
                raise RuntimeError("Hãy đóng toàn bộ trình duyệt đang chạy trước khi đổi thư mục dự án.")
            self.sessions.stop_all()

        resolved = Path(new_dir).expanduser().resolve()
        resolved.mkdir(parents=True, exist_ok=True)
        if self.workspace_cfg is not None:
            self.workspace_cfg.set_project_dir(resolved)

        new_store = ProfileStore(resolved)
        self.sessions.set_store(new_store)
        self.store = new_store
        return self.workspace_info()


def make_handler_class(app_ctx: AppContext) -> type[BaseHTTPRequestHandler]:
    """Create a request handler bound to *app_ctx*."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass

        def _send_json(self, status: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_bytes(self, status: int, content_type: str, data: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _read_raw_body(self) -> bytes:
            length_hdr = self.headers.get("Content-Length")
            if not length_hdr:
                return b""
            try:
                length = int(length_hdr)
            except ValueError as exc:
                raise ValueError("Content-Length không hợp lệ") from exc
            if length <= 0:
                return b""
            if length > 10 * 1024 * 1024:
                raise ValueError("Payload vượt quá 10MB")
            return self.rfile.read(length)

        def _read_json_body(self) -> dict[str, Any]:
            raw = self._read_raw_body()
            if not raw:
                return {}
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"JSON không hợp lệ: {exc}") from exc
            if not isinstance(data, dict):
                raise ValueError("Body JSON phải là object")
            return data

        def _client_ip(self) -> str:
            return str(self.client_address[0] if self.client_address else "")

        def _gateway_payload(self, restart_required: bool = False) -> dict[str, Any]:
            cfg = app_ctx.gateway_store.load()
            active_port = int(app_ctx.active_port or cfg["port"])
            return {
                **cfg,
                "active_port": active_port,
                "api_base_url": f"http://localhost:{active_port}",
                "api_v1_url": f"http://localhost:{active_port}/api/v1",
                "mcp_url": f"http://127.0.0.1:{active_port}/mcp",
                "sender": API_SENDER,
                "restart_required": restart_required,
            }

        def _serve_static(self, rel_path: str) -> None:
            target = (app_ctx.static_dir / rel_path).resolve()
            if not str(target).startswith(str(app_ctx.static_dir)) or not target.is_file():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Không tìm thấy tài nguyên"})
                return
            mime, _ = mimetypes.guess_type(str(target))
            ctype = (
                f"{mime or 'application/octet-stream'}; charset=utf-8"
                if (mime or "").startswith("text/") or mime == "application/javascript"
                else (mime or "application/octet-stream")
            )
            self._send_bytes(HTTPStatus.OK, ctype, target.read_bytes())

        def _safe_chrome_meta(self) -> tuple[str | None, bool | None]:
            try:
                info = find_installed_chromium()
                return (
                    str(info.get("version") or "") or None,
                    bool(info["supports_memory_flag"]) if "supports_memory_flag" in info else None,
                )
            except Exception:
                return (None, None)

        def _enrich_profile(
            self,
            p: dict[str, Any],
            running: dict[str, dict[str, Any]],
            chrome_meta: tuple[str | None, bool | None] | None = None,
        ) -> dict[str, Any]:
            pid = p["id"]
            ch_ver, ch_mem = chrome_meta if chrome_meta is not None else self._safe_chrome_meta()
            p["running"] = pid in running
            p["session"] = running.get(pid)
            p["pending_cookies_count"] = len(app_ctx.store.load_pending_cookies(pid))
            p["has_fingerprint"] = app_ctx.store.fingerprint_path(pid).exists()
            p["profile_dir"] = str(app_ctx.store.profile_dir(pid))
            p["hardware_audit"] = audit_profile_hardware(
                p,
                chrome_version=ch_ver,
                supports_memory_flag=ch_mem,
            )
            return p

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            try:
                if path == "/api/v1" or path.startswith("/api/v1/"):
                    gw_cfg = app_ctx.gateway_store.load()
                    if not is_loopback_ip(self._client_ip()) and not gw_cfg.get("allow_remote", False):
                        self._send_json(
                            HTTPStatus.FORBIDDEN,
                            {"success": False, "data": None, "message": "Remote access is disabled", "sender": API_SENDER},
                        )
                        return
                    v1_res = handle_local_api_v1_request(
                        "GET",
                        path,
                        parsed.query,
                        b"",
                        store=app_ctx.store,
                        sessions=app_ctx.sessions,
                        gateway_store=app_ctx.gateway_store,
                    )
                    if v1_res is not None:
                        self._send_json(v1_res[0], v1_res[1])
                        return

                if path == "/" or path == "/index.html":
                    self._serve_static("index.html")
                    return
                if path.startswith("/static/"):
                    self._serve_static(unquote(path[len("/static/") :]))
                    return
                if path == "/api/health":
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return
                if path == "/api/gateway":
                    self._send_json(HTTPStatus.OK, self._gateway_payload())
                    return
                if path == "/api/browsers/versions":
                    self._send_json(HTTPStatus.OK, op_browser_versions())
                    return
                if path == "/api/groups":
                    self._send_json(HTTPStatus.OK, {"groups": app_ctx.store.list_groups()})
                    return
                if path == "/api/proxies":
                    self._send_json(HTTPStatus.OK, {"proxies": app_ctx.store.list_proxies()})
                    return
                if path == "/api/extensions":
                    self._send_json(HTTPStatus.OK, {"extensions": app_ctx.store.list_extensions()})
                    return
                if path == "/api/workspace":
                    self._send_json(HTTPStatus.OK, app_ctx.workspace_info())
                    return
                if path == "/api/engine/status":
                    self._send_json(HTTPStatus.OK, app_ctx.engine.get_status())
                    return
                if path == "/api/engine/gpus":
                    os_name = qs.get("os", ["windows"])[0]
                    self._send_json(HTTPStatus.OK, {"gpus": app_ctx.engine.get_gpus(os_name)})
                    return
                if path == "/api/hardware/presets":
                    os_choice = qs.get("os", [None])[0] or None
                    browser = qs.get("browser", ["chrome"])[0]
                    self._send_json(
                        HTTPStatus.OK,
                        {"presets": list_hardware_presets(os_choice=os_choice, browser=browser)},
                    )
                    return
                if path == "/api/diagnostics/sites":
                    self._send_json(HTTPStatus.OK, {"sites": DIAGNOSTIC_TEST_SITES})
                    return
                if path == "/api/profiles":
                    profiles = app_ctx.store.list_profiles()
                    running = app_ctx.sessions.list_running()
                    chrome_meta = self._safe_chrome_meta()
                    enriched = [self._enrich_profile(p, running, chrome_meta=chrome_meta) for p in profiles]
                    self._send_json(HTTPStatus.OK, {"profiles": enriched})
                    return

                parts = [unquote(seg) for seg in path.strip("/").split("/") if seg]
                if len(parts) == 3 and parts[0] == "api" and parts[1] == "profiles":
                    pid = parts[2]
                    profile = app_ctx.store.get_profile(pid)
                    running = app_ctx.sessions.list_running()
                    self._send_json(HTTPStatus.OK, {"profile": self._enrich_profile(profile, running)})
                    return

                if len(parts) == 4 and parts[0] == "api" and parts[1] == "profiles" and parts[3] == "cookies":
                    pid = parts[2]
                    app_ctx.store.get_profile(pid)
                    result = app_ctx.sessions.export_cookies(pid)
                    fmt = qs.get("format", ["json"])[0].lower()
                    if fmt == "netscape":
                        text = format_cookies_netscape(result.get("cookies", []))
                        self._send_json(HTTPStatus.OK, {**result, "text": text})
                    else:
                        self._send_json(
                            HTTPStatus.OK,
                            {
                                **result,
                                "text": json.dumps(result.get("cookies", []), ensure_ascii=False, indent=2),
                            },
                        )
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Không tìm thấy endpoint: {path}"})
            except ProfileNotFoundError:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Không tìm thấy profile"})
            except ResourceNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            parts = [unquote(seg) for seg in path.strip("/").split("/") if seg]

            try:
                if path == "/mcp":
                    raw_bytes = self._read_raw_body()
                    status, resp_obj = handle_mcp_request(
                        raw_bytes,
                        headers=self.headers,
                        client_ip=self._client_ip(),
                        store=app_ctx.store,
                        sessions=app_ctx.sessions,
                        gateway_store=app_ctx.gateway_store,
                    )
                    if resp_obj is None:
                        self.send_response(status)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                    else:
                        self._send_json(status, resp_obj)
                    return

                if path == "/api/v1" or path.startswith("/api/v1/"):
                    gw_cfg = app_ctx.gateway_store.load()
                    if not is_loopback_ip(self._client_ip()) and not gw_cfg.get("allow_remote", False):
                        self._send_json(
                            HTTPStatus.FORBIDDEN,
                            {"success": False, "data": None, "message": "Remote access is disabled", "sender": API_SENDER},
                        )
                        return
                    raw_bytes = self._read_raw_body()
                    v1_res = handle_local_api_v1_request(
                        "POST",
                        path,
                        parsed.query,
                        raw_bytes,
                        store=app_ctx.store,
                        sessions=app_ctx.sessions,
                        gateway_store=app_ctx.gateway_store,
                    )
                    if v1_res is not None:
                        self._send_json(v1_res[0], v1_res[1])
                        return

                body = self._read_json_body()

                if path == "/api/gateway":
                    before = app_ctx.gateway_store.load()
                    updated = app_ctx.gateway_store.update(body)
                    restart_needed = (
                        int(updated["port"]) != int(app_ctx.active_port or before["port"])
                        or bool(updated["allow_remote"]) != bool(app_ctx.bind_allow_remote)
                    )
                    self._send_json(HTTPStatus.OK, self._gateway_payload(restart_required=restart_needed))
                    return
                if path == "/api/gateway/regenerate-token":
                    app_ctx.gateway_store.regenerate_token()
                    self._send_json(HTTPStatus.OK, self._gateway_payload())
                    return

                if path == "/api/groups":
                    grp = app_ctx.store.create_group(
                        str(body.get("name") or ""),
                        sort_order=int(body.get("sort_order") or 0),
                    )
                    self._send_json(HTTPStatus.CREATED, {"group": grp})
                    return
                if len(parts) == 4 and parts[0] == "api" and parts[1] == "groups" and parts[3] == "update":
                    so = body.get("sort_order")
                    grp = app_ctx.store.update_group(
                        parts[2],
                        str(body.get("name") or ""),
                        sort_order=int(so) if so is not None else None,
                    )
                    self._send_json(HTTPStatus.OK, {"group": grp})
                    return
                if len(parts) == 4 and parts[0] == "api" and parts[1] == "groups" and parts[3] == "delete":
                    app_ctx.store.delete_group(parts[2])
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if path == "/api/proxies":
                    px = app_ctx.store.create_proxy(
                        str(body.get("raw_proxy") or ""),
                        meta_data=body.get("meta_data"),
                    )
                    self._send_json(HTTPStatus.CREATED, {"proxy": px})
                    return
                if len(parts) == 4 and parts[0] == "api" and parts[1] == "proxies" and parts[3] == "delete":
                    app_ctx.store.delete_proxy(parts[2])
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if path == "/api/extensions":
                    ext = app_ctx.store.register_extension(
                        str(body.get("path") or ""),
                        name=body.get("name"),
                        version=body.get("version"),
                        is_active=bool(body.get("is_active", True)),
                        applied_group_ids=body.get("applied_group_ids"),
                    )
                    self._send_json(HTTPStatus.CREATED, {"extension": ext})
                    return
                if path == "/api/extensions/pick":
                    chosen = pick_folder_dialog(str(app_ctx.store.data_dir))
                    self._send_json(HTTPStatus.OK, {"cancelled": chosen is None, "path": chosen})
                    return
                if len(parts) == 4 and parts[0] == "api" and parts[1] == "extensions" and parts[3] == "state":
                    ext = app_ctx.store.update_extension_state(
                        parts[2],
                        active=bool(body.get("active", True)),
                        applied_group_ids=body.get("applied_group_ids"),
                    )
                    self._send_json(HTTPStatus.OK, {"extension": ext})
                    return
                if len(parts) == 4 and parts[0] == "api" and parts[1] == "extensions" and parts[3] == "delete":
                    app_ctx.store.delete_extension(parts[2])
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return

                if path == "/api/workspace/select":
                    target = str(body.get("project_dir") or "").strip()
                    if not target:
                        raise ValueError("Đường dẫn thư mục dự án không được để trống")
                    force_stop = bool(body.get("force_stop", False))
                    info = app_ctx.switch_project_dir(target, force_stop=force_stop)
                    self._send_json(HTTPStatus.OK, info)
                    return
                if path == "/api/workspace/open":
                    opened = open_folder_in_explorer(app_ctx.store.data_dir)
                    self._send_json(HTTPStatus.OK, {"ok": True, "path": str(opened)})
                    return
                if path == "/api/workspace/pick":
                    chosen = pick_folder_dialog(str(app_ctx.store.data_dir))
                    self._send_json(HTTPStatus.OK, {"cancelled": chosen is None, "path": chosen})
                    return

                if path == "/api/engine/download":
                    engine_target = body.get("engine", "chrome")
                    self._send_json(HTTPStatus.OK, app_ctx.engine.start_binary_download(target=engine_target))
                    return
                if path == "/api/proxy/parse":
                    parsed_proxy = parse_proxy_string(body.get("raw", ""))
                    self._send_json(HTTPStatus.OK, {"connection": parsed_proxy})
                    return
                if path == "/api/proxy/check":
                    res = check_proxy(body.get("connection", body))
                    self._send_json(HTTPStatus.OK, res)
                    return
                if path == "/api/hardware/check":
                    ch_ver, ch_mem = self._safe_chrome_meta()
                    audit = audit_profile_hardware(
                        body,
                        chrome_version=ch_ver,
                        supports_memory_flag=ch_mem,
                    )
                    self._send_json(HTTPStatus.OK, {"audit": audit})
                    return
                if path == "/api/hardware/recommend":
                    ch_ver, ch_mem = self._safe_chrome_meta()
                    prof_in = body.get("profile") if isinstance(body.get("profile"), dict) else body
                    preset_id = body.get("preset_id") or None
                    randomize = bool(body.get("randomize", False))
                    rec = recommend_hardware_for_profile(
                        prof_in,
                        preset_id=preset_id,
                        randomize=randomize,
                        chrome_version=ch_ver,
                    )
                    merged = {
                        **prof_in,
                        "hardware": {
                            **(prof_in.get("hardware") if isinstance(prof_in.get("hardware"), dict) else {}),
                            **rec["hardware"],
                        },
                        "software": {
                            **(prof_in.get("software") if isinstance(prof_in.get("software"), dict) else {}),
                            **rec["software"],
                        },
                    }
                    audit = audit_profile_hardware(
                        merged,
                        chrome_version=ch_ver,
                        supports_memory_flag=ch_mem,
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "hardware": rec["hardware"],
                            "software": rec["software"],
                            "preset": rec.get("preset"),
                            "audit": audit,
                        },
                    )
                    return
                if path == "/api/profiles":
                    created = app_ctx.store.create_profile(body)
                    ch_ver, ch_mem = self._safe_chrome_meta()
                    audit = audit_profile_hardware(created, chrome_version=ch_ver, supports_memory_flag=ch_mem)
                    self._send_json(HTTPStatus.CREATED, {"profile": created, "hardware_audit": audit})
                    return

                if len(parts) == 4 and parts[0] == "api" and parts[1] == "profiles":
                    pid, action = parts[2], parts[3]
                    if action == "clone":
                        cloned = app_ctx.store.clone_profile(
                            pid,
                            new_seed=bool(body.get("new_seed", True)),
                            copy_browser_data=bool(body.get("copy_browser_data", False)),
                        )
                        self._send_json(HTTPStatus.CREATED, {"profile": cloned})
                        return
                    if action == "random-seed":
                        updated = app_ctx.store.update_profile(pid, {"hardware": {"seed": generate_seed()}})
                        app_ctx.store.clear_fingerprint(pid)
                        self._send_json(HTTPStatus.OK, {"profile": updated})
                        return
                    if action == "clear-data":
                        if app_ctx.sessions.is_running(pid):
                            app_ctx.sessions.stop_profile(pid)
                        app_ctx.store.clear_browser_data(pid)
                        self._send_json(HTTPStatus.OK, {"ok": True})
                        return
                    if action == "open-folder":
                        app_ctx.store.get_profile(pid)
                        opened = open_folder_in_explorer(app_ctx.store.profile_dir(pid))
                        self._send_json(HTTPStatus.OK, {"ok": True, "path": str(opened)})
                        return
                    if action == "desktop-shortcut":
                        profile = app_ctx.store.get_profile(pid)
                        br = (profile.get("software", {}).get("browser") or "chrome").lower()
                        icon_path = (
                            check_camoufox_installed().get("path")
                            if br == "firefox"
                            else find_installed_chromium().get("path")
                        )
                        lnk = create_desktop_shortcut(
                            profile_id=pid,
                            profile_name=profile.get("name", pid),
                            project_dir=app_ctx.store.data_dir,
                            app_script=app_ctx.app_script,
                            icon_path=icon_path,
                        )
                        self._send_json(HTTPStatus.OK, {"ok": True, "shortcut_path": str(lnk)})
                        return
                    if action == "launch":
                        replace_active = bool(body.get("replace_active", False))
                        rp = body.get("remote_port")
                        remote_port = int(rp) if rp is not None and str(rp).strip() != "" else None
                        gw_cfg = app_ctx.gateway_store.load()
                        session = app_ctx.sessions.launch_profile(
                            pid,
                            replace_active=replace_active,
                            remote_port=remote_port,
                            default_launch_args=str(gw_cfg.get("default_launch_args") or ""),
                        )
                        self._send_json(HTTPStatus.OK, {"session": session})
                        return
                    if action == "pin":
                        pinned_val = bool(body.get("pinned", True))
                        updated = app_ctx.store.update_profile(pid, {"pinned": pinned_val})
                        self._send_json(HTTPStatus.OK, {"profile": updated})
                        return
                    if action == "request":
                        res = op_request_profile(app_ctx.store, app_ctx.sessions, pid, body)
                        self._send_json(HTTPStatus.OK, res)
                        return
                    if action == "restore":
                        restored = app_ctx.store.restore_profile(pid)
                        self._send_json(HTTPStatus.OK, {"profile": restored})
                        return
                    if action == "stop":
                        res = app_ctx.sessions.stop_profile(pid)
                        self._send_json(HTTPStatus.OK, res)
                        return
                    if action == "navigate":
                        res = app_ctx.sessions.navigate_profile(pid, body.get("url", ""))
                        self._send_json(HTTPStatus.OK, res)
                        return
                    if action == "focus":
                        res = app_ctx.sessions.focus_profile(pid)
                        self._send_json(HTTPStatus.OK, res)
                        return
                    if action == "diagnostics":
                        include_tls = bool(body.get("include_tls", True))
                        auto_launch = bool(body.get("auto_launch", True))
                        gw_cfg = app_ctx.gateway_store.load()
                        report = app_ctx.sessions.run_profile_diagnostics(
                            pid,
                            include_tls=include_tls,
                            auto_launch=auto_launch,
                            default_launch_args=str(gw_cfg.get("default_launch_args") or ""),
                        )
                        self._send_json(HTTPStatus.OK, {"report": report})
                        return
                    if action == "open-test-sites":
                        site_ids = body.get("site_ids")
                        extra_urls = body.get("extra_urls")
                        items = resolve_test_site_urls(
                            site_ids if isinstance(site_ids, list) else None,
                            extra_urls if isinstance(extra_urls, list) else None,
                        )
                        auto_launch = bool(body.get("auto_launch", True))
                        gw_cfg = app_ctx.gateway_store.load()
                        res = app_ctx.sessions.open_profile_tabs(
                            pid,
                            [it["url"] for it in items],
                            auto_launch=auto_launch,
                            default_launch_args=str(gw_cfg.get("default_launch_args") or ""),
                        )
                        self._send_json(HTTPStatus.OK, {**res, "sites": items})
                        return
                    if action == "cookies":
                        app_ctx.store.get_profile(pid)
                        res = app_ctx.sessions.import_cookies(pid, body.get("raw", ""))
                        self._send_json(HTTPStatus.OK, res)
                        return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Không tìm thấy endpoint: {path}"})
            except ProfileNotFoundError:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Không tìm thấy profile"})
            except ResourceNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except RuntimeError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        def do_PUT(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            parts = [unquote(seg) for seg in parsed.path.strip("/").split("/") if seg]
            try:
                body = self._read_json_body()
                if len(parts) == 3 and parts[0] == "api" and parts[1] == "profiles":
                    pid = parts[2]
                    updated = app_ctx.store.update_profile(pid, body)
                    running = app_ctx.sessions.is_running(pid)
                    ch_ver, ch_mem = self._safe_chrome_meta()
                    audit = audit_profile_hardware(updated, chrome_version=ch_ver, supports_memory_flag=ch_mem)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "profile": updated,
                            "needs_restart": running,
                            "hardware_audit": audit,
                        },
                    )
                    return
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Không tìm thấy endpoint: {parsed.path}"})
            except ProfileNotFoundError:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Không tìm thấy profile"})
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        def do_DELETE(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            parts = [unquote(seg) for seg in parsed.path.strip("/").split("/") if seg]
            try:
                if len(parts) == 3 and parts[0] == "api" and parts[1] == "profiles":
                    pid = parts[2]
                    if app_ctx.sessions.is_running(pid):
                        app_ctx.sessions.stop_profile(pid)
                    keep_data = qs.get("keep_data", ["0"])[0] in ("1", "true")
                    app_ctx.store.delete_profile(pid, delete_data=not keep_data)
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return
                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Không tìm thấy endpoint: {parsed.path}"})
            except ProfileNotFoundError:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Không tìm thấy profile"})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    return Handler


class LocalManagerServer:
    """Lifecycle wrapper around ThreadingHTTPServer + BrowserSessionManager."""

    def __init__(
        self,
        data_dir: str | Path,
        static_dir: str | Path,
        host: str = "127.0.0.1",
        port: int = 8765,
        *,
        workspace_config_file: str | Path | None = None,
        gateway_config_file: str | Path | None = None,
        write_port_file: bool = False,
    ) -> None:
        self.app_ctx = AppContext(
            data_dir=data_dir,
            static_dir=static_dir,
            workspace_config_file=workspace_config_file,
            gateway_config_file=gateway_config_file,
        )
        handler_cls = make_handler_class(self.app_ctx)
        self.httpd = ThreadingHTTPServer((host, port), handler_cls)
        self.httpd.daemon_threads = True
        self.host = host
        self.port = self.httpd.server_address[1]
        self.app_ctx.active_port = self.port
        self.app_ctx.bind_host = host
        self._http_port_file: Path | None = None
        if write_port_file:
            self._http_port_file = Path(data_dir).resolve() / "http.port"
            self._http_port_file.parent.mkdir(parents=True, exist_ok=True)
            self._http_port_file.write_text(str(self.port), encoding="utf-8")
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        display_host = "127.0.0.1" if self.host in ("0.0.0.0", "") else self.host
        return f"http://{display_host}:{self.port}"

    def start_background(self) -> None:
        self._thread = threading.Thread(
            target=self.httpd.serve_forever,
            name="cloak-manager-http",
            daemon=True,
        )
        self._thread.start()

    def serve_forever(self) -> None:
        self.httpd.serve_forever()

    def shutdown(self) -> None:
        self.app_ctx.sessions.stop_all()
        self.httpd.shutdown()
        self.httpd.server_close()
        if self._http_port_file and self._http_port_file.is_file():
            try:
                if self._http_port_file.read_text(encoding="utf-8").strip() == str(self.port):
                    self._http_port_file.unlink(missing_ok=True)
            except OSError:
                pass
