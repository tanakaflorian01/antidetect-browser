"""Local unauthenticated HTTP CONNECT relay -> authenticated HTTP/HTTPS/SOCKS5 upstream."""

from __future__ import annotations

import base64
import select
import socket
import socketserver
import ssl
import threading


class _RelayServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


class LocalSocks5HttpRelay:
    """Exposes a local unauthenticated HTTP proxy forwarding TCP via SOCKS5 or HTTP(S) + auth."""

    def __init__(
        self,
        upstream_host: str,
        upstream_port: int,
        username: str = "",
        password: str = "",
        *,
        upstream_type: str = "socks5",
    ) -> None:
        self.upstream_host = upstream_host
        self.upstream_port = int(upstream_port)
        self.username = username
        self.password = password
        self.upstream_type = (upstream_type or "socks5").lower()
        self._server: _RelayServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0

    def _auth_header_line(self) -> str:
        if not self.username and not self.password:
            return ""
        token = base64.b64encode(f"{self.username}:{self.password}".encode("utf-8")).decode("ascii")
        return f"Proxy-Authorization: Basic {token}\r\n"

    def _open_http_upstream(self) -> socket.socket:
        raw_sock = socket.create_connection((self.upstream_host, self.upstream_port), timeout=20.0)
        if self.upstream_type == "https":
            ctx = ssl.create_default_context()
            raw_sock = ctx.wrap_socket(raw_sock, server_hostname=self.upstream_host)
        raw_sock.settimeout(None)
        return raw_sock

    def start(self) -> int:
        relay = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                import socks

                try:
                    line = self.rfile.readline(8192).decode("latin1", errors="replace").strip()
                    if not line:
                        return
                    parts = line.split()
                    if len(parts) < 2:
                        return
                    method, target = parts[0].upper(), parts[1]

                    # Read incoming HTTP headers
                    headers: list[str] = []
                    while True:
                        hline = self.rfile.readline(8192)
                        if not hline or hline in (b"\r\n", b"\n"):
                            break
                        headers.append(hline.decode("latin1", errors="replace"))

                    if method == "CONNECT":
                        if ":" in target:
                            host, port_s = target.rsplit(":", 1)
                            port = int(port_s)
                        else:
                            host, port = target, 443
                    else:
                        from urllib.parse import urlsplit

                        sp = urlsplit(target)
                        host = sp.hostname or ""
                        port = sp.port or (443 if sp.scheme == "https" else 80)

                    if not host:
                        return

                    if relay.upstream_type in ("http", "https"):
                        upstream = relay._open_http_upstream()
                        auth_line = relay._auth_header_line()
                        if method == "CONNECT":
                            connect_req = (
                                f"CONNECT {host}:{port} HTTP/1.1\r\n"
                                f"Host: {host}:{port}\r\n"
                                f"{auth_line}\r\n"
                            ).encode("latin1")
                            upstream.sendall(connect_req)
                            resp_buf = b""
                            while b"\r\n\r\n" not in resp_buf and len(resp_buf) < 8192:
                                chunk = upstream.recv(1024)
                                if not chunk:
                                    break
                                resp_buf += chunk
                            status_line = resp_buf.split(b"\r\n", 1)[0].decode("latin1", errors="replace")
                            if " 200 " not in status_line:
                                upstream.close()
                                self.wfile.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                                return
                            self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                            self.wfile.flush()
                            extra_idx = resp_buf.find(b"\r\n\r\n")
                            if extra_idx >= 0 and len(resp_buf) > extra_idx + 4:
                                self.connection.sendall(resp_buf[extra_idx + 4 :])
                        else:
                            filtered = [
                                h
                                for h in headers
                                if not h.lower().startswith(("proxy-connection:", "proxy-authorization:"))
                            ]
                            req_payload = f"{method} {target} HTTP/1.1\r\n{auth_line}" + "".join(filtered) + "\r\n"
                            upstream.sendall(req_payload.encode("latin1"))
                        self._pipe(self.connection, upstream)
                        return

                    upstream = socks.socksocket()
                    upstream.set_proxy(
                        socks.SOCKS5,
                        relay.upstream_host,
                        relay.upstream_port,
                        rdns=True,
                        username=relay.username or None,
                        password=relay.password or None,
                    )
                    upstream.settimeout(20.0)
                    upstream.connect((host, port))
                    upstream.settimeout(None)

                    if method == "CONNECT":
                        self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                        self.wfile.flush()
                    else:
                        from urllib.parse import urlsplit

                        sp = urlsplit(target)
                        req_path = sp.path or "/"
                        if sp.query:
                            req_path += f"?{sp.query}"
                        req_line = f"{method} {req_path} HTTP/1.1\r\n"
                        filtered = [
                            h for h in headers if not h.lower().startswith("proxy-connection:")
                        ]
                        upstream.sendall((req_line + "".join(filtered) + "\r\n").encode("latin1"))

                    self._pipe(self.connection, upstream)
                except Exception:
                    try:
                        self.wfile.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                    except Exception:
                        pass

            @staticmethod
            def _pipe(client_sock: socket.socket, upstream_sock: socket.socket) -> None:
                sockets = [client_sock, upstream_sock]
                try:
                    while True:
                        readable, _, errored = select.select(sockets, [], sockets, 60.0)
                        if errored or not readable:
                            break
                        for sock in readable:
                            data = sock.recv(65536)
                            if not data:
                                return
                            other = upstream_sock if sock is client_sock else client_sock
                            other.sendall(data)
                except Exception:
                    pass
                finally:
                    try:
                        upstream_sock.close()
                    except Exception:
                        pass

        self._server = _RelayServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name=f"socks-relay-{self.port}",
            daemon=True,
        )
        self._thread.start()
        return self.port

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None

    @property
    def local_http_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"
