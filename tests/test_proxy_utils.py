"""Unit tests for proxy string parser."""

from __future__ import annotations

import unittest

from cloak_manager.proxy_utils import parse_proxy_string


class TestProxyUtils(unittest.TestCase):
    def test_parse_formats(self) -> None:
        self.assertEqual(
            parse_proxy_string("1.2.3.4:8080"),
            {
                "proxy_type": "http",
                "proxy_host": "1.2.3.4",
                "proxy_port": "8080",
                "proxy_username": "",
                "proxy_password": "",
            },
        )
        self.assertEqual(
            parse_proxy_string("1.2.3.4:9000:user1:pass1"),
            {
                "proxy_type": "http",
                "proxy_host": "1.2.3.4",
                "proxy_port": "9000",
                "proxy_username": "user1",
                "proxy_password": "pass1",
            },
        )
        self.assertEqual(
            parse_proxy_string("socks5://myuser:p%40ss@proxy.example.com:1080"),
            {
                "proxy_type": "socks5",
                "proxy_host": "proxy.example.com",
                "proxy_port": "1080",
                "proxy_username": "myuser",
                "proxy_password": "p@ss",
            },
        )

    def test_invalid_port(self) -> None:
        with self.assertRaises(ValueError):
            parse_proxy_string("1.2.3.4:99999")


if __name__ == "__main__":
    unittest.main()
