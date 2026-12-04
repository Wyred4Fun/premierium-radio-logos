import unittest

import clean_job as job
import web_logos as w


class WebLogos(unittest.TestCase):
    def test_page_logos_best_first_and_not_the_song_picture(self):
        page = b"""<html><head>
        <link rel="icon" href="/fav.png">
        <link rel="apple-touch-icon" sizes="180x180" href="/touch180.png">
        <link rel="apple-touch-icon" sizes="57x57" href="/touch57.png">
        <meta property="og:image" content="/img/logo.png">
        <meta name="twitter:image" content="/art/nowplaying.jpg">
        </head></html>"""
        got = w.candidates(page, "https://x.example/home")
        self.assertEqual(got, ["https://x.example/img/logo.png", "https://x.example/touch180.png",
                               "https://x.example/touch57.png", "https://x.example/fav.png"])

    def test_tunein_page_gives_the_large_logo(self):
        self.assertEqual(w.tunein_logo("https://tunein.com/radio/Yesterday-USA-Radio-Red-s248154/"),
                         "https://cdn-profiles.tunein.com/s248154/images/logog.png")
        self.assertIsNone(w.tunein_logo("https://example.com/"))

    def test_tunein_name_search_takes_only_the_same_name(self):
        import json
        answer = json.dumps({"body": [
            {"item": "station", "text": "Yesterday USA Radio Blue", "guide_id": "s7396"},
            {"item": "station", "text": "Yesterday USA Radio Red", "guide_id": "s248154"}]}).encode()
        real_get, real_good = w.get, w.good_picture
        w.get, w.good_picture = lambda url, limit=0: answer, lambda url: True
        try:
            self.assertEqual(w.tunein_by_name({"name": "Yesterday USA Radio Red"}),
                             ("https://cdn-profiles.tunein.com/s248154/images/logog.png", "TuneIn name search"))
            self.assertIsNone(w.tunein_by_name({"name": "Yesterday USA"})[0])  # a part of a name is not the name
            self.assertIsNone(w.tunein_by_name({"name": "Radio"})[0])  # nothing left to identify it
        finally:
            w.get, w.good_picture = real_get, real_good

    def test_directory_search_takes_only_the_same_name(self):
        page = (b'<img class="station__title__logo" src="//cdn.example/a.png" alt="Hot 108 JAMZ">'
                b'<img class="station__title__logo" src="//cdn.example/b.png" alt="Hot 108 Jamz Classics">')
        real_get, real_good = w.get, w.good_picture
        w.get, w.good_picture = lambda url, limit=0: page, lambda url, min_side=0: True
        try:
            got = w.listing_by_name({"name": "Hot 108 Jamz"}, "https://x.example/s?q=%s", w.ORB_ITEM, 80, "Directory")
            self.assertEqual(got, ("https://cdn.example/a.png", "Directory"))
            self.assertIsNone(w.listing_by_name({"name": "Hot 108"}, "https://x.example/s?q=%s", w.ORB_ITEM, 80, "Directory")[0])
        finally:
            w.get, w.good_picture = real_get, real_good

    def test_page_logo_images_skip_sponsors_and_song_art(self):
        page = (b'<img src="/img/sponsor-logo.png"><img src="/art/nowplaying-logo.jpg">'
                b'<img class="site-logo" src="/img/station.png"><img alt="logo" src="data:image/gif;base64,AAAA">')
        self.assertEqual(w.page_images(page, "https://x.example/"), ["https://x.example/img/station.png"])

    def test_stations_without_a_logo_most_played_first(self):
        rows = [{"stationuuid": "1", "favicon": "", "clickcount": 5, "name": "a"}, {"stationuuid": "2", "favicon": "https://x/y.png", "clickcount": 99, "name": "b"},
                {"stationuuid": "3", "favicon": "", "clickcount": "50", "name": "c"}, {"favicon": "", "clickcount": 1, "name": "no id"}]
        self.assertEqual([o["name"] for o in w.stations_without_logo(rows)], ["c", "a"])

    def test_job_refuses_addresses_that_name_this_machine_or_a_private_network(self):
        for bad in ("http://127.0.0.1/a.png", "http://10.0.0.5/a.png", "http://169.254.169.254/x", "http://localhost/a.png",
                    "ftp://example.com/a.png", "file:///etc/passwd", "http://printer.local/a.png"):
            self.assertFalse(job.web_address(bad), bad)
            self.assertIsNone(job.download(bad), bad)
        self.assertTrue(job.web_address("https://example.com/a.png"))

    def test_finder_does_not_take_song_art_by_path_only(self):
        page = b'<meta property="og:image" content="https://discoverfm.example/logo.png"><meta name="twitter:image" content="https://x.example/art/now.jpg">'
        self.assertEqual(w.candidates(page, "https://x.example/"), ["https://discoverfm.example/logo.png"])

    def test_job_reads_the_found_addresses(self):
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "web.tsv")
            open(p, "w", newline="").write("# head\r\nu1\thttps://a/b.png\r\nbad line\r\nu2\tnot-a-url\thomepage\r\n")
            self.assertEqual(job.web_logos(p), ["https://a/b.png"])
            self.assertEqual(job.web_logos(os.path.join(d, "missing.tsv")), [])


if __name__ == "__main__":
    unittest.main()
