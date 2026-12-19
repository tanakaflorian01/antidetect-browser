"""Proxy string parser and live proxy connectivity / GeoIP tester."""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import unquote, urlparse

from .models import build_proxy_url


def parse_proxy_string(raw: str) -> dict[str, Any]:
    """Parse common proxy notations into structured connection fields.

    Supports:
    - ``http://user:pass@host:port`` / ``https://...`` / ``socks5://...``
    - ``host:port:user:pass``
    - ``host:port``
    - ``user:pass@host:port``
    """
    text = (raw or "").strip()
    if not text:
        raise ValueError("Chuỗi proxy trống")

    if "://" in text:
        parsed = urlparse(text)
        scheme = (parsed.scheme or "http").lower()
        if scheme == "socks5h":
            scheme = "socks5"
        if scheme not in ("http", "https", "socks5"):
            raise ValueError(f"Giao thức proxy không hỗ trợ: {scheme}")
        if not parsed.hostname or not parsed.port:
            raise ValueError("Proxy thiếu host hoặc port")
        return {
            "proxy_type": scheme,
            "proxy_host": parsed.hostname,
            "proxy_port": str(parsed.port),
            "proxy_username": unquote(parsed.username or ""),
            "proxy_password": unquote(parsed.password or ""),
        }

    # `user:pass@host:port`
    if "@" in text:
        creds, addr = text.rsplit("@", 1)
        if ":" in creds:
            user, password = creds.split(":", 1)
        else:
            user, password = creds, ""
        host, port = _split_host_port(addr)
        return {
            "proxy_type": "http",
            "proxy_host": host,
            "proxy_port": port,
            "proxy_username": user,
            "proxy_password": password,
        }

    # `host:port:user:pass` or `host:port`
    parts = text.split(":")
    if len(parts) == 2:
        host, port = _validate_host_port(parts[0], parts[1])
        return {
            "proxy_type": "http",
            "proxy_host": host,
            "proxy_port": port,
            "proxy_username": "",
            "proxy_password": "",
        }
    if len(parts) == 4:
        host, port = _validate_host_port(parts[0], parts[1])
        return {
            "proxy_type": "http",
            "proxy_host": host,
            "proxy_port": port,
            "proxy_username": parts[2],
            "proxy_password": parts[3],
        }
    raise ValueError("Không nhận diện được định dạng proxy (dùng ip:port, ip:port:user:pass, hoặc scheme://user:pass@ip:port)")


def _split_host_port(addr: str) -> tuple[str, str]:
    if addr.startswith("[") and "]:" in addr:
        host, port = addr[1:].split("]:", 1)
        return _validate_host_port(host, port)
    if addr.count(":") != 1:
        raise ValueError(f"Địa chỉ host:port không hợp lệ: {addr}")
    host, port = addr.split(":", 1)
    return _validate_host_port(host, port)


def _validate_host_port(host: str, port: str) -> tuple[str, str]:
    h = host.strip()
    p = port.strip()
    if not h:
        raise ValueError("Host proxy trống")
    try:
        p_int = int(p)
    except ValueError as exc:
        raise ValueError(f"Port không hợp lệ: {p}") from exc
    if not (1 <= p_int <= 65535):
        raise ValueError(f"Port phải trong khoảng 1..65535: {p_int}")
    return h, str(p_int)


def check_proxy(connection: dict[str, Any], *, timeout: float = 10.0) -> dict[str, Any]:
    """Test proxy connectivity and inspect exit IP + GeoIP info via httpx."""
    import httpx

    proxy_url = build_proxy_url({**connection, "proxy_enabled": True})
    if not proxy_url:
        return {"ok": False, "error": "Thiếu Host hoặc Port proxy"}

    start = time.perf_counter()
    try:
        with httpx.Client(proxy=proxy_url, timeout=timeout, follow_redirects=True) as client:
            # Primary: ip-api returns IP, country, city, timezone, ISP in a single fast call
            try:
                resp = client.get(
                    "http://ip-api.com/json/?fields=status,message,country,countryCode,regionName,city,timezone,query,isp"
                )
                latency_ms = int((time.perf_counter() - start) * 1000)
                if resp.status_code == 200:
                    data = resp.json()
                    if data.get("status") == "success":
                        return {
                            "ok": True,
                            "ip": data.get("query"),
                            "country": data.get("country"),
                            "country_code": data.get("countryCode"),
                            "city": data.get("city") or data.get("regionName"),
                            "timezone": data.get("timezone"),
                            "isp": data.get("isp"),
                            "latency_ms": latency_ms,
                        }
            except Exception:
                pass

            # Fallback: ipify
            resp2 = client.get("https://api.ipify.org?format=json")
            resp2.raise_for_status()
            latency_ms = int((time.perf_counter() - start) * 1000)
            ip = resp2.json().get("ip")
            return {"ok": True, "ip": ip, "latency_ms": latency_ms}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
