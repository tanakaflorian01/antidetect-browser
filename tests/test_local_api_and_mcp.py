"""Integration tests for AntiProfile Local API v1, MCP server, and HTTP request forwarding."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cloak_manager.local_api import API_SENDER
from cloak_manager.server import LocalManagerServer


class TestLocalApiAndMcp(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        static_dir = Path(__file__).resolve().parent.parent / "static"
        self.data_dir = self.tmp_path / "data"
        self.gw_cfg = self.tmp_path / "gateway.json"
        self.server = LocalManagerServer(
            data_dir=self.data_dir,
            static_dir=static_dir,
            host="127.0.0.1",
            port=0,
            gateway_config_file=self.gw_cfg,
            write_port_file=True,
        )
        self.server.start_background()
        self.base = self.server.url

    def tearDown(self) -> None:
        self.server.shutdown()
        port_file = self.data_dir / "http.port"
        self.assertFalse(port_file.exists())
        self.tmp.cleanup()

    def _req(
        self,
        method: str,
        path: str,
        body: dict | str | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict | str]:
        raw: bytes | None = None
        hdrs = dict(headers or {})
        if isinstance(body, dict):
            raw = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        elif isinstance(body, str):
            raw = body.encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(f"{self.base}{path}", data=raw, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                txt = resp.read().decode("utf-8")
                return resp.status, (json.loads(txt) if txt else "")
        except urllib.error.HTTPError as exc:
            try:
                txt = exc.read().decode("utf-8")
                return exc.code, (json.loads(txt) if txt else "")
            finally:
                exc.close()

    def test_v1_health_port_file_and_versions(self) -> None:
        port_file = self.data_dir / "http.port"
        self.assertTrue(port_file.is_file())
        self.assertEqual(port_file.read_text(encoding="utf-8").strip(), str(self.server.port))

        st, res = self._req("GET", "/api/v1")
        self.assertEqual(st, 200)
        self.assertEqual(res["success"], True)
        self.assertEqual(res["data"], "AntiProfile Local API")
        self.assertIsNone(res["message"])
        self.assertEqual(res["sender"], "AntiProfile Manager v1.0")
        self.assertEqual(res["sender"], API_SENDER)

        st, vers = self._req("GET", "/api/v1/browsers/versions")
        self.assertEqual(st, 200)
        self.assertTrue(vers["success"])
        self.assertIn("chromium", vers["data"])
        self.assertIn("firefox", vers["data"])

    def test_v1_profile_lifecycle_enums_pin_and_delete(self) -> None:
        # Invalid profile ID error envelope (HTTP 200, success=False)
        st, bad = self._req("GET", "/api/v1/profiles/not-real-id")
        self.assertEqual(st, 200)
        self.assertEqual(
            bad,
            {
                "success": False,
                "data": None,
                "message": "Invalid profile id",
                "sender": API_SENDER,
            },
        )

        # Create with Brave (browser_type=5), Windows (os_type=1), custom UA
        st, created = self._req(
            "POST",
            "/api/v1/profiles/create",
            {
                "name": "Brave API Account",
                "raw_proxy": "socks5://127.0.0.1:5000",
                "browser_type": 5,
                "os_type": "windows",
                "custom_user_agent": "Mozilla/5.0 CustomUA/1.0",
                "canvas_mode": 1,
                "note": "API Note",
            },
        )
        self.assertEqual(st, 200)
        self.assertTrue(created["success"])
        pid = created["data"]["id"]
        self.assertEqual(created["data"]["browser"]["name"], "brave")
        self.assertEqual(created["data"]["raw_proxy"], "socks5://127.0.0.1:5000")
        self.assertFalse("fingerprint" in created["data"])

        internal = self.server.app_ctx.store.get_profile(pid)
        self.assertEqual(internal["software"]["browser_brand"], "Brave")
        self.assertTrue(internal["software"]["custom_ua_enabled"])

        # Update omitting custom_user_agent disables manual UA; raw_proxy=null preserves proxy
        st, upd1 = self._req(
            "POST",
            f"/api/v1/profiles/update/{pid}",
            {"name": "Brave Updated", "raw_proxy": None},
        )
        self.assertEqual(st, 200)
        self.assertTrue(upd1["success"])
        self.assertEqual(upd1["data"]["name"], "Brave Updated")
        self.assertEqual(upd1["data"]["raw_proxy"], "socks5://127.0.0.1:5000")
        internal2 = self.server.app_ctx.store.get_profile(pid)
        self.assertFalse(internal2["software"]["custom_ua_enabled"])

        # Update with raw_proxy="" clears proxy
        st, upd2 = self._req("POST", f"/api/v1/profiles/update/{pid}", {"raw_proxy": ""})
        self.assertEqual(st, 200)
        self.assertEqual(upd2["data"]["raw_proxy"], "")

        # Pin / unpin
        st, pinned = self._req("GET", f"/api/v1/profiles/pin/{pid}?state=true")
        self.assertEqual(st, 200)
        self.assertTrue(pinned["data"]["pinned"])

        # Create a 2nd profile and verify paginated list & pinned ordering
        st, created2 = self._req("POST", "/api/v1/profiles/create", {"name": "AAA Second", "browser_type": "firefox"})
        self.assertTrue(created2["success"], created2.get("message"))
        pid2 = created2["data"]["id"]
        self.assertEqual(created2["data"]["browser"]["name"], "firefox")

        st, lst = self._req("GET", "/api/v1/profiles?page=1&page_size=10&sort=2")
        self.assertEqual(st, 200)
        self.assertEqual(lst["data"]["total"], 2)
        self.assertEqual(lst["data"]["data"][0]["id"], pid)  # Pinned comes first

        # Soft delete moves to trash
        st, d_soft = self._req("GET", f"/api/v1/profiles/delete/{pid2}?mode=soft")
        self.assertEqual(st, 200)
        self.assertTrue(d_soft["success"])
        st, after_soft = self._req("GET", f"/api/v1/profiles/{pid2}")
        self.assertFalse(after_soft["success"])

        # Hard delete cleans directory
        st, d_hard = self._req("GET", f"/api/v1/profiles/delete/{pid}?mode=hard")
        self.assertTrue(d_hard["success"])
        self.assertFalse((self.data_dir / pid).exists())

    def test_v1_groups_proxies_extensions(self) -> None:
        # Group CRUD
        st, g_create = self._req("POST", "/api/v1/groups/create", {"name": "Marketing", "sort_order": 5})
        self.assertTrue(g_create["success"])
        gid = g_create["data"]["id"]

        st, g_upd = self._req("POST", f"/api/v1/groups/update/{gid}", {"name": "Marketing EU", "sort_order": 2})
        self.assertEqual(g_upd["data"]["name"], "Marketing EU")
        self.assertEqual(g_upd["data"]["sort_order"], 2)

        st, g_list = self._req("GET", "/api/v1/groups?search=Marketing")
        self.assertEqual(g_list["data"]["total"], 1)

        # Proxy CRUD
        st, px_c = self._req("POST", "/api/v1/proxies/create", {"raw_proxy": "http://u:p@127.0.0.1:8888"})
        self.assertTrue(px_c["success"])
        px_id = px_c["data"]["id"]
        st, px_u = self._req("POST", f"/api/v1/proxies/update/{px_id}", {"raw_proxy": "socks5://127.0.0.1:9999"})
        self.assertEqual(px_u["data"]["raw_proxy"], "socks5://127.0.0.1:9999")
        st, px_l = self._req("GET", "/api/v1/proxies?search=9999")
        self.assertEqual(px_l["data"]["total"], 1)

        # Extensions register & toggle state scoped by group
        ext_dir = self.tmp_path / "ext_ublock"
        ext_dir.mkdir()
        (ext_dir / "manifest.json").write_text(json.dumps({"name": "uBlock Test", "version": "1.2.3"}), encoding="utf-8")
        reg = self.server.app_ctx.store.register_extension(str(ext_dir), ext_id="ext_test_1", is_active=False)
        self.assertEqual(reg["name"], "uBlock Test")

        st, ex_toggle = self._req(
            "GET",
            f"/api/v1/extensions/update-state/ext_test_1?active=true&applied_group_ids={gid}",
        )
        self.assertTrue(ex_toggle["success"])
        self.assertEqual(self.server.app_ctx.store.get_active_extension_paths(gid), [str(ext_dir.resolve())])
        self.assertEqual(self.server.app_ctx.store.get_active_extension_paths("other-group"), [])

        # Delete group & proxy
        self._req("GET", f"/api/v1/groups/delete/{gid}")
        self._req("GET", f"/api/v1/proxies/delete/{px_id}")

    def test_v1_profile_http_request_with_cookies(self) -> None:
        captured: dict[str, str] = {}

        class EchoHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: object) -> None:
                pass

            def do_POST(self) -> None:
                ln = int(self.headers.get("Content-Length") or "0")
                captured["cookie"] = self.headers.get("Cookie", "")
                captured["x_custom"] = self.headers.get("X-Test", "")
                captured["body"] = self.rfile.read(ln).decode("utf-8")
                out = json.dumps({"ok": True, "echo_cookie": captured["cookie"]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        target_srv = ThreadingHTTPServer(("127.0.0.1", 0), EchoHandler)
        t = threading.Thread(target=target_srv.serve_forever, daemon=True)
        t.start()
        try:
            _, created = self._req("POST", "/api/v1/profiles/create", {"name": "Req Profile"})
            pid = created["data"]["id"]
            self._req(
                "POST",
                f"/api/profiles/{pid}/cookies",
                {"raw": json.dumps([{"name": "sid", "value": "abc999", "domain": "127.0.0.1", "path": "/"}])},
            )
            port = target_srv.server_address[1]
            st, res = self._req(
                "POST",
                f"/api/v1/profiles/request/{pid}",
                {
                    "url": f"http://127.0.0.1:{port}/submit",
                    "method": "POST",
                    "headers": {"X-Test": "cloak-v1"},
                    "body": json.dumps({"hello": "world"}),
                    "include_cookies": True,
                },
            )
            self.assertEqual(st, 200)
            self.assertTrue(res["success"])
            self.assertEqual(res["data"]["status_code"], 200)
            self.assertIn("sid=abc999", captured["cookie"])
            self.assertEqual(captured["x_custom"], "cloak-v1")
            self.assertIn("world", captured["body"])
        finally:
            target_srv.shutdown()
            target_srv.server_close()

    def test_mcp_auth_origin_and_tool_calls(self) -> None:
        # 1. MCP disabled by default -> 404
        st, _ = self._req("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(st, 404)

        # 2. Enable MCP via UI gateway endpoint
        st, gw = self._req("POST", "/api/gateway", {"mcp_enabled": True})
        self.assertEqual(st, 200)
        self.assertTrue(gw["mcp_enabled"])
        token = gw["mcp_token"]

        # 3. Missing / wrong token -> 401
        st, _ = self._req("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "ping"})
        self.assertEqual(st, 401)
        st, _ = self._req(
            "POST",
            "/mcp",
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={"Authorization": "Bearer wrong-token"},
        )
        self.assertEqual(st, 401)

        # 4. External Origin -> 403 DNS rebinding guard
        st, _ = self._req(
            "POST",
            "/mcp",
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={"Authorization": f"Bearer {token}", "Origin": "https://evil.example"},
        )
        self.assertEqual(st, 403)

        # 5. Valid initialize + tools/list + tools/call
        auth_hdr = {"Authorization": f"Bearer {token}", "Origin": "http://localhost:9495"}
        st, init_res = self._req(
            "POST",
            "/mcp",
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            headers=auth_hdr,
        )
        self.assertEqual(st, 200)
        self.assertEqual(init_res["result"]["protocolVersion"], "2025-06-18")

        st, tools_res = self._req(
            "POST",
            "/mcp",
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            headers=auth_hdr,
        )
        tool_names = [t["name"] for t in tools_res["result"]["tools"]]
        self.assertIn("start_profile", tool_names)
        self.assertIn("request_via_profile", tool_names)

        st, call_res = self._req(
            "POST",
            "/mcp",
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "create_profile", "arguments": {"name": "MCP Created", "browser_type": 5}},
            },
            headers=auth_hdr,
        )
        self.assertEqual(st, 200)
        self.assertFalse(call_res["result"]["isError"])
        created_obj = json.loads(call_res["result"]["content"][0]["text"])
        self.assertEqual(created_obj["browser"]["name"], "brave")


if __name__ == "__main__":
    unittest.main()
