"""Offline safety checks for untrusted external artwork entering the local bundle."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('sync_stock_icons', ROOT / 'scripts/sync_stock_icons.py')
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


class StockIconImporterTests(unittest.TestCase):
    def test_active_and_external_svg_content_is_rejected(self):
        for fragment in [
            '<script>alert(1)</script>', '<foreignObject/>', '<image href="https://example.org/a.png"/>',
            '<path onclick="alert(1)"/>', '<use href="https://example.org/a.svg#p"/>',
            '<style>@import "https://example.org/a.css";</style>',
            '<path fill="url(https://example.org/a.svg#p)"/>', '<animateTransform/>',
            '<text>A</text>',
        ]:
            with self.subTest(fragment=fragment), self.assertRaises(ValueError):
                sync.validate_svg(('<svg xmlns="http://www.w3.org/2000/svg">' + fragment + '</svg>').encode())

    def test_local_gradients_and_geometry_survive_without_xml_stylesheet(self):
        data = b'''<?xml-stylesheet href="https://example.org/a.css"?>
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><defs>
        <linearGradient id="g"><stop stop-color="red"/></linearGradient></defs>
        <path d="M0 0h24v24H0Z" fill="url(#g)"/></svg>'''
        safe = sync.validate_svg(data)
        self.assertNotIn(b'example.org', safe)
        self.assertIn(b'url(#g)', safe)

    def test_xml_entities_are_rejected(self):
        with self.assertRaises(ValueError):
            sync.validate_svg(b'<!DOCTYPE svg [<!ENTITY a SYSTEM "file:///private">]><svg>&a;</svg>')


if __name__ == '__main__':
    unittest.main()
