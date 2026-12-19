"""Verify every DOM element ID referenced by static/app.js exists in static/index.html."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class TestFrontendDom(unittest.TestCase):
    def test_all_js_ids_present_in_html(self) -> None:
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")

        html_ids = set(re.findall(r'id="([^"]+)"', html))
        js_ids = set(re.findall(r'\$\("([^"]+)"\)', js))

        missing = sorted(js_ids - html_ids)
        self.assertEqual(missing, [], f"Missing DOM IDs in index.html: {missing}")

        for expected in (
            "btnOpenGatewayModal",
            "btnOpenResourcesModal",
            "fNewTabUrl",
            "gwApiUrl",
            "gwAllowRemote",
            "gwMcpEnabled",
            "gwMcpToken",
            "gwMcpConfigPreview",
            "fBrowserBrand",
            "fSearchEngine",
            "fHwPreset",
            "btnApplyHwPreset",
            "btnAutoFitHardware",
            "fAutoSyncHardware",
            "hwCompatAlert",
            "sumCompatBox",
            "statWarnings",
            "quickCheckModal",
            "btnRunQuickCheck",
            "qcChecksBody",
            "qcSitesList",
            "btnOpenSelectedSites",
        ):
            self.assertIn(expected, html_ids)


if __name__ == "__main__":
    unittest.main()
