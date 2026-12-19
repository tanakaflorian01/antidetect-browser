"""Unit tests for JSON & Netscape cookie parsing and formatting."""

from __future__ import annotations

import unittest

from cloak_manager.cookies import format_cookies_netscape, parse_cookies_input


class TestCookies(unittest.TestCase):
    def test_parse_extension_json(self) -> None:
        raw = """[
          {
            "domain": ".example.com",
            "expirationDate": 1893456000.5,
            "httpOnly": true,
            "name": "session_id",
            "path": "/",
            "sameSite": "no_restriction",
            "secure": false,
            "value": "abc123"
          }
        ]"""
        cookies = parse_cookies_input(raw)
        self.assertEqual(len(cookies), 1)
        c = cookies[0]
        self.assertEqual(c["name"], "session_id")
        self.assertEqual(c["domain"], ".example.com")
        self.assertEqual(c["expires"], 1893456000.5)
        self.assertEqual(c["sameSite"], "None")
        self.assertTrue(c["httpOnly"])

    def test_parse_netscape_roundtrip(self) -> None:
        netscape = (
            "# Netscape HTTP Cookie File\n"
            "#HttpOnly_.test.com\tTRUE\t/\tTRUE\t1893456000\tsid\tval99\n"
            "sub.test.com\tFALSE\t/app\tFALSE\t0\tpref\tdark\n"
        )
        cookies = parse_cookies_input(netscape)
        self.assertEqual(len(cookies), 2)
        self.assertTrue(cookies[0]["httpOnly"])
        self.assertTrue(cookies[0]["secure"])
        self.assertEqual(cookies[1]["path"], "/app")
        self.assertNotIn("expires", cookies[1])

        exported = format_cookies_netscape(cookies)
        self.assertIn("#HttpOnly_.test.com\tTRUE\t/\tTRUE\t1893456000\tsid\tval99", exported)
        self.assertIn("sub.test.com\tFALSE\t/app\tFALSE\t0\tpref\tdark", exported)


if __name__ == "__main__":
    unittest.main()
