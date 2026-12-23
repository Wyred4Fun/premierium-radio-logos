"""Tests for the pure parts of browser_fetch.py (no browser needed)."""
import io
import os
import tempfile
import unittest

from PIL import Image

import browser_fetch as bf


class Helpers(unittest.TestCase):
    def test_ext_of(self):
        self.assertEqual(bf.ext_of("image/png; charset=x", "http://a/b"), "png")
        self.assertEqual(bf.ext_of("application/octet-stream", "http://a/b/logo.JPEG?x=1"), "jpg")
        self.assertIsNone(bf.ext_of("text/html", "http://a/b"))

    def test_size_of(self):
        buf = io.BytesIO()
        Image.new("RGB", (120, 80)).save(buf, "PNG")
        self.assertEqual(bf.size_of(buf.getvalue(), "png"), (120, 80))
        self.assertIsNone(bf.size_of(b"not a picture", "png"))
        self.assertGreaterEqual(min(bf.size_of(b"<svg/>", "svg")), bf.MIN_SIDE)

    def test_read_requests(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "r.tsv")
            open(p, "w").write("# c\n\nkgbi\thttps://example.com/a\nbad id\thttps://x.y\nnoaddr\tftp://x\nok_2\t https://example.org/b.png \n")
            self.assertEqual(bf.read_requests(p), [("kgbi", "https://example.com/a"), ("ok_2", "https://example.org/b.png")])


if __name__ == "__main__":
    unittest.main()
