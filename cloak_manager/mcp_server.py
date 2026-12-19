"""Streamable HTTP Model Context Protocol (MCP) server for AI agents."""

from __future__ import annotations

import hmac
import ipaddress
import json
from typing import Any
from urllib.parse import urlparse

from .local_api import (
    op_browser_versions,
    op_create_profile,
    op_delete_profile,
    op_get_profile,
    op_list_profiles,
    op_pin_profile,
    op_request_profile,
    op_start_profile,
    op_stop_profile,
    op_update_profile,
)
from .launcher import BrowserSessionManager
from .storage import (
    GatewayConfigStore,
    ProfileNotFoundError,
    ProfileStore,
    ResourceNotFoundError,
)

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
_LOCAL_ORIGINS = {"localhost", "127.0.0.1", "::1"}


def _tool_def(name: str, description: str, properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
    }
    if required:
        schema["required"] = required
    return {
        "name": name,
        "description": description,
        "inputSchema": schema,
    }


MCP_TOOLS: list[dict[str, Any]] = [
    _tool_def(
        "list_profiles",
        "List browser profiles with pagination, keyword search, and sort order (0 newest, 1 oldest, 2 A-Z, 3 Z-A).",
        {
            "page": {"type": "integer", "default": 1},
            "page_size": {"type": "integer", "default": 30},
            "search": {"type": "string"},
            "sort": {"type": "integer", "default": 0},
        },
    ),
    _tool_def("get_profile", "Retrieve a single profile by ID.", {"id": {"type": "string"}}, ["id"]),
    _tool_def(
        "create_profile",
        "Create a new browser profile. Only 'name' is required; supports browser_type (1 Chrome, 2 Firefox, 3 Edge, 4 Opera, 5 Brave), os_type (1..5), raw_proxy, etc.",
        {
            "name": {"type": "string"},
            "group_id": {"type": "string"},
            "raw_proxy": {"type": "string"},
            "browser_type": {"type": ["integer", "string"]},
            "browser_version": {"type": "string"},
            "os_type": {"type": ["integer", "string"]},
            "canvas_mode": {"type": ["integer", "string"]},
            "note": {"type": "string"},
            "startup_urls": {"type": "string"},
        },
        ["name"],
    ),
    _tool_def(
        "update_profile",
        "Partially update an existing profile by ID.",
        {
            "id": {"type": "string"},
            "name": {"type": "string"},
            "group_id": {"type": "string"},
            "raw_proxy": {"type": "string"},
            "note": {"type": "string"},
        },
        ["id"],
    ),
    _tool_def(
        "delete_profile",
        "Delete a profile ('soft' moves to trash, 'hard' removes profile and disk data).",
        {
            "id": {"type": "string"},
            "mode": {"type": "string", "enum": ["soft", "hard"], "default": "soft"},
        },
        ["id"],
    ),
    _tool_def(
        "start_profile",
        "Launch the browser for a profile and return websocket_debugging_url and remote_debugging_port.",
        {
            "id": {"type": "string"},
            "remote_debugging_port": {"type": "integer"},
            "window_size": {"type": "string"},
            "window_pos": {"type": "string"},
            "window_scale": {"type": "number"},
            "skip_proxy_check": {"type": "boolean"},
            "addition_args": {"type": "string"},
        },
        ["id"],
    ),
    _tool_def("stop_profile", "Close the running browser for a profile.", {"id": {"type": "string"}}, ["id"]),
    _tool_def(
        "pin_profile",
        "Pin or unpin a profile to keep it sorted at the top.",
        {
            "id": {"type": "string"},
            "state": {"type": "boolean", "default": True},
        },
        ["id"],
    ),
    _tool_def(
        "request_via_profile",
        "Send an HTTP/HTTPS request through a profile's proxy and stored cookies.",
        {
            "id": {"type": "string"},
            "url": {"type": "string"},
            "method": {"type": "string", "default": "GET"},
            "headers": {"type": "object"},
            "body": {"type": "string"},
            "include_cookies": {"type": "boolean", "default": True},
            "timeout_seconds": {"type": "integer", "default": 30},
        },
        ["id", "url"],
    ),
    _tool_def("list_browser_versions", "List installed Chromium and Firefox (Camoufox) versions.", {}),
    _tool_def(
        "list_groups",
        "List profile groups with pagination.",
        {
            "page": {"type": "integer", "default": 1},
            "page_size": {"type": "integer", "default": 30},
            "search": {"type": "string"},
            "sort": {"type": "integer", "default": 0},
        },
    ),
    _tool_def("get_group", "Get a group by ID.", {"id": {"type": "string"}}, ["id"]),
    _tool_def(
        "create_group",
        "Create a new profile group.",
        {"name": {"type": "string"}, "sort_order": {"type": "integer", "default": 0}},
        ["name"],
    ),
    _tool_def(
        "update_group",
        "Update a group's name and sort_order.",
        {"id": {"type": "string"}, "name": {"type": "string"}, "sort_order": {"type": "integer"}},
        ["id", "name"],
    ),
    _tool_def("delete_group", "Delete a group by ID.", {"id": {"type": "string"}}, ["id"]),
    _tool_def(
        "list_proxies",
        "List shared proxies with pagination.",
        {
            "page": {"type": "integer", "default": 1},
            "page_size": {"type": "integer", "default": 30},
            "search": {"type": "string"},
            "sort": {"type": "integer", "default": 0},
        },
    ),
    _tool_def("get_proxy", "Get a shared proxy by ID.", {"id": {"type": "string"}}, ["id"]),
    _tool_def("create_proxy", "Add a proxy string to the shared proxy store.", {"raw_proxy": {"type": "string"}}, ["raw_proxy"]),
    _tool_def(
        "update_proxy",
        "Update an existing shared proxy string.",
        {"id": {"type": "string"}, "raw_proxy": {"type": "string"}},
        ["id", "raw_proxy"],
    ),
    _tool_def("delete_proxy", "Delete a shared proxy by ID.", {"id": {"type": "string"}}, ["id"]),
    _tool_def("list_extensions", "List registered browser extensions.", {}),
    _tool_def(
        "set_extension_state",
        "Enable or disable an extension globally or for specific group IDs.",
        {
            "id": {"type": "string"},
            "active": {"type": "boolean"},
            "applied_group_ids": {"type": "string"},
        },
        ["id", "active"],
    ),
]


def is_loopback_ip(ip_str: str) -> bool:
    clean = (ip_str or "").strip()
    if not clean:
        return False
    if clean.startswith("::ffff:"):
        clean = clean[7:]
    try:
        return ipaddress.ip_address(clean).is_loopback
    except ValueError:
        return clean in ("localhost", "127.0.0.1", "::1")


def check_origin_localhost(origin_header: str | None) -> bool:
    raw = (origin_header or "").strip()
    if not raw:
        return True
    try:
        host = (urlparse(raw).hostname or "").lower()
    except ValueError:
        return False
    return host in _LOCAL_ORIGINS


def validate_mcp_access(
    *,
    headers: Any,
    client_ip: str,
    gateway_cfg: dict[str, Any],
) -> tuple[int, dict[str, Any]] | None:
    """Enforce AntiProfile MCP security rules: 404 disabled, 403 origin/remote, 401 token."""
    if not gateway_cfg.get("mcp_enabled", False):
        return 404, {"error": "MCP server is disabled"}

    origin = headers.get("Origin") or headers.get("origin") or ""
    if origin and not check_origin_localhost(origin):
        return 403, {"error": "Forbidden Origin (DNS rebinding guard)"}

    if not is_loopback_ip(client_ip) and not gateway_cfg.get("allow_remote", False):
        return 403, {"error": "Remote access is disabled"}

    auth = (headers.get("Authorization") or headers.get("authorization") or "").strip()
    expected = str(gateway_cfg.get("mcp_token") or "")
    if not auth.lower().startswith("bearer "):
        return 401, {"error": "Missing Bearer token"}
    provided = auth[7:].strip()
    if not expected or not hmac.compare_digest(provided, expected):
        return 401, {"error": "Invalid Bearer token"}

    return None


def _execute_tool(
    name: str,
    args: dict[str, Any],
    *,
    store: ProfileStore,
    sessions: BrowserSessionManager,
    gateway_store: GatewayConfigStore,
) -> Any:
    if name == "list_profiles":
        return op_list_profiles(
            store,
            page=int(args.get("page") or 1),
            page_size=int(args.get("page_size") or 30),
            search=str(args.get("search") or ""),
            sort=int(args.get("sort") or 0),
        )
    if name == "get_profile":
        return op_get_profile(store, str(args.get("id") or ""))
    if name == "create_profile":
        return op_create_profile(store, args)
    if name == "update_profile":
        pid = str(args.get("id") or "")
        patch = {k: v for k, v in args.items() if k != "id"}
        return op_update_profile(store, pid, patch)
    if name == "delete_profile":
        op_delete_profile(
            store,
            sessions,
            str(args.get("id") or ""),
            mode=str(args.get("mode") or "soft"),
        )
        return {"deleted": True}
    if name == "start_profile":
        pid = str(args.get("id") or "")
        params = {k: v for k, v in args.items() if k != "id"}
        return op_start_profile(store, sessions, gateway_store, pid, params)
    if name == "stop_profile":
        op_stop_profile(store, sessions, str(args.get("id") or ""))
        return {"stopped": True}
    if name == "pin_profile":
        return op_pin_profile(
            store,
            str(args.get("id") or ""),
            state=bool(args.get("state", True)),
        )
    if name == "request_via_profile":
        pid = str(args.get("id") or "")
        payload = {k: v for k, v in args.items() if k != "id"}
        return op_request_profile(store, sessions, pid, payload)
    if name == "list_browser_versions":
        return op_browser_versions()
    if name == "list_groups":
        return store.list_groups_paginated(
            page=int(args.get("page") or 1),
            page_size=int(args.get("page_size") or 30),
            search=str(args.get("search") or ""),
            sort=int(args.get("sort") or 0),
        )
    if name == "get_group":
        return store.get_group(str(args.get("id") or ""))
    if name == "create_group":
        return store.create_group(str(args.get("name") or ""), sort_order=int(args.get("sort_order") or 0))
    if name == "update_group":
        so = args.get("sort_order")
        return store.update_group(
            str(args.get("id") or ""),
            str(args.get("name") or ""),
            sort_order=int(so) if so is not None else None,
        )
    if name == "delete_group":
        store.delete_group(str(args.get("id") or ""))
        return {"deleted": True}
    if name == "list_proxies":
        return store.list_proxies_paginated(
            page=int(args.get("page") or 1),
            page_size=int(args.get("page_size") or 30),
            search=str(args.get("search") or ""),
            sort=int(args.get("sort") or 0),
        )
    if name == "get_proxy":
        return store.get_proxy(str(args.get("id") or ""))
    if name == "create_proxy":
        return store.create_proxy(str(args.get("raw_proxy") or ""))
    if name == "update_proxy":
        return store.update_proxy(str(args.get("id") or ""), str(args.get("raw_proxy") or ""))
    if name == "delete_proxy":
        store.delete_proxy(str(args.get("id") or ""))
        return {"deleted": True}
    if name == "list_extensions":
        return store.list_extensions()
    if name == "set_extension_state":
        grp_raw = args.get("applied_group_ids")
        gids = (
            [g.strip() for g in str(grp_raw).split(",") if g.strip()]
            if grp_raw is not None
            else None
        )
        return store.update_extension_state(
            str(args.get("id") or ""),
            active=bool(args.get("active", True)),
            applied_group_ids=gids,
        )
    raise ValueError(f"Unknown tool: {name}")


def _rpc_result(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle_mcp_request(
    body_bytes: bytes,
    *,
    headers: Any,
    client_ip: str,
    store: ProfileStore,
    sessions: BrowserSessionManager,
    gateway_store: GatewayConfigStore,
) -> tuple[int, dict[str, Any] | None]:
    """Process one Streamable HTTP POST /mcp JSON-RPC 2.0 request."""
    cfg = gateway_store.load()
    denied = validate_mcp_access(headers=headers, client_ip=client_ip, gateway_cfg=cfg)
    if denied is not None:
        return denied

    try:
        msg = json.loads(body_bytes.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return 400, _rpc_error(None, -32700, f"Parse error: {exc}")

    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
        return 400, _rpc_error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid JSON-RPC 2.0 request")

    rpc_id = msg.get("id")
    method = str(msg.get("method") or "")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

    # JSON-RPC Notification (no id) -> accepted with 202 and empty body
    if "id" not in msg or rpc_id is None:
        return 202, None

    if method == "initialize":
        req_ver = str(params.get("protocolVersion") or "").strip()
        neg_ver = req_ver if req_ver in SUPPORTED_PROTOCOL_VERSIONS else SUPPORTED_PROTOCOL_VERSIONS[0]
        return 200, _rpc_result(
            rpc_id,
            {
                "protocolVersion": neg_ver,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "antiprofile-mcp", "version": "1.0.0"},
            },
        )

    if method == "ping":
        return 200, _rpc_result(rpc_id, {})

    if method == "tools/list":
        return 200, _rpc_result(rpc_id, {"tools": MCP_TOOLS})

    if method == "tools/call":
        tool_name = str(params.get("name") or "").strip()
        tool_args = params.get("arguments")
        if tool_args is None:
            tool_args = {}
        if not isinstance(tool_args, dict):
            return 200, _rpc_error(rpc_id, -32602, "Tool arguments must be an object")
        try:
            out = _execute_tool(
                tool_name,
                tool_args,
                store=store,
                sessions=sessions,
                gateway_store=gateway_store,
            )
            return 200, _rpc_result(
                rpc_id,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(out, ensure_ascii=False, indent=2),
                        }
                    ],
                    "isError": False,
                },
            )
        except (ProfileNotFoundError, ResourceNotFoundError, ValueError, RuntimeError) as exc:
            return 200, _rpc_result(
                rpc_id,
                {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                },
            )
        except Exception as exc:
            return 200, _rpc_error(rpc_id, -32603, f"Internal error: {exc}")

    return 200, _rpc_error(rpc_id, -32601, f"Method not found: {method}")
