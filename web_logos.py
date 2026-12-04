"""Finds logos for internet stations that Radio Browser lists without a logo address.

For each US station with no favicon (most played first) it looks, in this order, at
  1. the station's own homepage: og:image / twitter:image, then the biggest apple-touch-icon or png/svg icon,
  2. TuneIn, when the homepage is a TuneIn page (its large logo, logog, 600 px),
and keeps the first picture that really loads, is a picture, and is at least MIN_SIDE pixels on its short side.
Result: web_logos.tsv rows "stationuuid TAB logo address TAB where it was found".
"""
import io
import ipaddress
import socket
import re
import sys
import threading
import time
import json
import html
import urllib.parse
import urllib.request

AGENT = "Mozilla/5.0 (compatible; premierium-radio-logos)"
MIN_SIDE = 96
PAUSE_SAME_SITE = 1.5
HOST_PAUSE = {"opml.radiotime.com": 0.25, "cdn-profiles.tunein.com": 0.1, "onlineradiobox.com": 0.5, "cdn.onlineradiobox.com": 0.1,
              "mytuner-radio.com": 0.5, "static2.mytuner.mobi": 0.1}  # TuneIn's own servers are built for many requests; ordinary websites get the long pause
TUNEIN_SEARCH = "https://opml.radiotime.com/Search.ashx"
FILLER = {"radio", "fm", "am", "the", "station", "stream", "streaming", "online", "live", "internet", "network"}
META = re.compile(r"<meta\b[^>]*>", re.I)
LINK = re.compile(r"<link\b[^>]*>", re.I)
ATTR = re.compile(r"""([a-zA-Z:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
TUNEIN_STATION = re.compile(r"tunein\.com/radio/[^/?#]*-(s\d+)", re.I)
NOW_PLAYING = re.compile(r"now-?playing|album-?art|/art/|/covers?/", re.I)  # tested on the path only, never the host
_last = {}
_lock = threading.Lock()


def attrs(tag):
    return {m.group(1).lower(): html.unescape(m.group(2) if m.group(2) is not None else m.group(3)) for m in ATTR.finditer(tag)}


def site(url):
    return urllib.parse.urlsplit(url).netloc.lower()


def public_url(url):
    """True for an http(s) address whose host is on the public internet (no loopback, private, link-local or reserved address)."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    try:
        infos = socket.getaddrinfo(parts.hostname, None)
    except OSError:
        return False
    return bool(infos) and all(ipaddress.ip_address(i[4][0]).is_global for i in infos)


class _PublicRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not public_url(urllib.parse.urljoin(req.full_url, newurl)):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_PublicRedirects)


def get(url, limit=3_000_000):
    """The bytes at url, or None. Waits a little between two requests to the same site."""
    if not public_url(url):
        return None
    host = site(url)
    with _lock:  # one reserved slot per request, so threads on the same site still wait their turn
        slot = max(_last.get(host, 0) + HOST_PAUSE.get(host, PAUSE_SAME_SITE), time.time())
        _last[host] = slot
    wait = slot - time.time()
    if wait > 0:
        time.sleep(wait)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": AGENT})
        with _opener.open(req, timeout=10) as r:
            end, parts, size = time.time() + 20, [], 0  # a slow trickle is given up on after 20 s in all
            while size < limit and time.time() < end:
                chunk = r.read(65536)
                if not chunk:
                    return b"".join(parts)
                parts.append(chunk)
                size += len(chunk)
            return None
    except Exception:
        return None


def candidates(page, base):
    """Logo addresses named in a page, best first."""
    text = page.decode("utf-8", "replace")
    found = []
    for tag in META.findall(text):
        a = attrs(tag)
        key = (a.get("property") or a.get("name") or "").lower()
        if key in ("og:image", "og:image:secure_url", "twitter:image", "twitter:image:src") and a.get("content"):
            found.append((0, a["content"]))
    for tag in LINK.findall(text):
        a = attrs(tag)
        rel = (a.get("rel") or "").lower()
        href = a.get("href")
        if not href or "icon" not in rel:
            continue
        sizes = re.search(r"(\d+)x\d+", a.get("sizes", ""))
        big = int(sizes.group(1)) if sizes else 0
        if "apple-touch" in rel:
            found.append((1, href, -big))
        elif re.search(r"\.(png|svg|webp|jpe?g)(\?|$)", href, re.I):
            found.append((2, href, -big))
    found.sort(key=lambda c: (c[0], c[2] if len(c) > 2 else 0))
    out = []
    for c in found:
        url = urllib.parse.urljoin(base, c[1])
        if NOW_PLAYING.search(urllib.parse.urlsplit(url).path):
            continue  # the picture of the song playing now changes with every song: not the station's logo
        if url.startswith("http") and url not in out:
            out.append(url)
    return out


def good_picture(url, min_side=MIN_SIDE):
    """True when url loads as a picture the cleaner can read (not SVG) and is at least min_side pixels on its short side."""
    data = get(url)
    if not data:
        return False
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            return min(im.size) >= min_side
    except Exception:
        return False


def tunein_logo(url):
    m = TUNEIN_STATION.search(url or "")
    if not m:
        return None
    return "https://cdn-profiles.tunein.com/%s/images/logog.png" % m.group(1).lower()


def find(station):
    """(address, where) for one Radio Browser station, or (None, why)."""
    home = (station.get("homepage") or "").strip()
    t = tunein_logo(home)
    if t:
        return (t, "TuneIn") if good_picture(t) else (None, "TuneIn logo missing or too small")
    if home.startswith("http") and not t:
        page = get(home)
        if page:
            for c in candidates(page, home)[:6]:
                if good_picture(c):
                    return c, "homepage"
            return None, "homepage has no usable picture"
        return None, "homepage not reached"
    return None, "no homepage"


def name_words(text):
    """The words that identify a station name: lower case, punctuation gone, filler words (radio, fm, the ...) left out."""
    return [w for w in re.sub(r"[^0-9a-z]+", " ", (text or "").lower()).split() if w not in FILLER]


def tunein_by_name(station):
    """(address, where) from a TuneIn search for the station's name. Only a result whose name has exactly the same identifying words is taken
    (a station with a single word, or none, is never searched: too easy to pick another station)."""
    name = re.sub(r"\s+", " ", str(station.get("name") or "")).strip()
    words = name_words(name)
    if len(words) < 2 and not (len(words) == 1 and len(words[0]) >= 5):
        return None, "name too short to search"
    raw = get(TUNEIN_SEARCH + "?" + urllib.parse.urlencode({"query": name, "types": "station", "render": "json"}))
    if not raw:
        return None, "TuneIn search not reached"
    try:
        body = json.loads(raw.decode("utf-8", "replace")).get("body") or []
    except ValueError:
        return None, "TuneIn search unreadable"
    for item in body:
        if not isinstance(item, dict) or item.get("item") != "station":
            continue
        if name_words(item.get("text")) == words:
            addr = tunein_logo("tunein.com/radio/x-%s" % str(item.get("guide_id") or "").lower())
            if addr and good_picture(addr):
                return addr, "TuneIn name search"
    return None, "no TuneIn station with this name"


ORB_ITEM = re.compile(r'<img class="station__title__logo" src="([^"]+)" alt="([^"]*)"', re.I)
MT_ITEM = re.compile(r'<img class="lazy"[^>]*data-src="([^"]+)" alt="([^"]*)"', re.I)


def listing_by_name(station, url, item, min_side, where):
    """(address, where) from a directory's search page: the first result whose name has exactly the station's identifying words and whose picture loads."""
    name = re.sub(r"\s+", " ", str(station.get("name") or "")).strip()
    words = name_words(name)
    if len(words) < 2 and not (len(words) == 1 and len(words[0]) >= 5):
        return None, "name too short to search"
    page = get(url % urllib.parse.quote_plus(name))
    if not page:
        return None, where + " search not reached"
    for src, alt in item.findall(page.decode("utf-8", "replace")):
        if name_words(html.unescape(alt)) == words:
            addr = urllib.parse.urljoin(url, src)
            if addr.startswith("//"):
                addr = "https:" + addr
            if good_picture(addr, min_side):
                return addr, where
    return None, "no " + where + " station with this name"


def directories_by_name(station):
    """Online Radio Box (US stations only), then MyTuner."""
    got = listing_by_name(station, "https://onlineradiobox.com/search?cs=us&q=%s", ORB_ITEM, 80, "Online Radio Box")
    if got[0]:
        return got
    return listing_by_name(station, "https://mytuner-radio.com/search/?q=%s", MT_ITEM, MIN_SIDE, "MyTuner")


IMG = re.compile(r"<img\b[^>]*>", re.I)
LOGO_WORD = re.compile(r"logo", re.I)
NOT_THIS_LOGO = re.compile(r"sponsor|partner|facebook|twitter|instagram|youtube|google|apple|android|app-?store|play-?store|spotify|alexa|tunein|iheart|footer|banner|advert|\bad\b|paypal|donat", re.I)
ROOT_ICONS = ["/apple-touch-icon.png", "/apple-touch-icon-precomposed.png", "/android-chrome-512x512.png", "/android-chrome-192x192.png", "/favicon-196x196.png",
              "/favicon-192x192.png"]


def page_images(page, base):
    """Addresses of the pictures a page marks as its logo (an <img> whose address, alt text, class or id says "logo"), in page order."""
    out = []
    for tag in IMG.findall(page.decode("utf-8", "replace")):
        a = attrs(tag)
        src = a.get("src") or a.get("data-src") or ""
        label = " ".join([src, a.get("alt", ""), a.get("class", ""), a.get("id", "")])
        if not src or src.startswith("data:") or not LOGO_WORD.search(label) or NOT_THIS_LOGO.search(label):
            continue
        url = urllib.parse.urljoin(base, src)
        if url.startswith("http") and url not in out and not NOW_PLAYING.search(urllib.parse.urlsplit(url).path):
            out.append(url)
    return out


def homepage_logo_images(station):
    """(address, where): for a homepage that was reached but gave no picture in its head - the page's own logo image, then the usual icon file names."""
    home = (station.get("homepage") or "").strip()
    if not home.startswith("http") or tunein_logo(home):
        return None, "no homepage"
    page = get(home)
    if not page:
        return None, "homepage not reached"
    for c in page_images(page, home)[:4]:
        if good_picture(c):
            return c, "homepage logo image"
    root = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(home))
    for path in ROOT_ICONS:
        if good_picture(root + path):
            return root + path, "homepage icon file"
    return None, "homepage has no logo image"


def clicks(o):
    try:
        return int(o.get("clickcount") or 0)
    except (TypeError, ValueError):
        return 0


def stations_without_logo(rows):
    out = [o for o in rows if isinstance(o, dict) and o.get("stationuuid") and not str(o.get("favicon") or "").startswith("http")]
    out.sort(key=lambda o: -clicks(o))
    return out


if __name__ == "__main__":
    from concurrent.futures import ThreadPoolExecutor, as_completed
    src, start, count = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    find = {"names": tunein_by_name, "dirs": directories_by_name, "images": homepage_logo_images}.get(sys.argv[4] if len(sys.argv) > 4 else "", find)
    with open(src, encoding="utf-8") as fh:
        rows = stations_without_logo(json.load(fh))[start:start + count]
    hits = 0
    with ThreadPoolExecutor(24) as pool:
        futures = {pool.submit(find, o): o for o in rows}
        for f in as_completed(futures):
            o = futures[f]
            try:
                addr, where = f.result()
            except Exception as e:  # one odd record is skipped, not the whole run
                addr, where = None, "error: %s" % type(e).__name__
            hits += bool(addr)
            name = re.sub(r"\s+", " ", str(o.get("name") or "")).strip()[:40]
            print("%s\t%s\t%s\t%s" % (o["stationuuid"], addr or "", where, name), flush=True)
    print("found %d of %d" % (hits, len(rows)), file=sys.stderr)
