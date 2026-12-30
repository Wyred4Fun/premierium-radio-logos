#!/usr/bin/env python3
"""
(2026-11-15, his ask: every radio logo a clean see-through PNG, stored on GitHub) The cleaning step of the logo job, after the table is built
(build_radio_logos.py). Every logo the app may show - each picture in the table, and (his pick) every Radio Browser US station's own logo - is downloaded
once and looked at (clean_logos.py): a plain white or near-white ground is taken off and the clean PNG kept in logos/<2>/<name>.png. (2026-11-19, his ask,
after Wikipedia answered his Onn's own requests with 429) Every other picture - see-through ones, ones with a ground of their own - is kept there too, as it
is (made smaller, as a PNG), so the app loads every logo from this repo and never asks Wikipedia or a station's site itself. The PNG's name is the first 16 letters of the SHA-1 of the logo's address as the app has it,
so the app finds the clean copy of any logo from its address alone; the table gets one line "=<name>.<version>" for each clean copy (<version>: the first
8 letters of the SHA-1 of the file, so a copy made again is fetched again; a line the app's reader of older builds skips: it wants four fields).

Polite and resumable like the table: Wikimedia's pictures are fetched as its 330 px thumbnails (its full-size host refuses a run like this), a pause
between requests to the same site, a cache (radio_logos_clean.json.gz) so a picture is looked at once (again after LOOK_DAYS, or when the cleaning
changes: CLEAN_WAY), and the run stops at its deadline, leaving the rest for the next.
(2026-12-30, his rule: this is a logo library) A copy is never removed. A picture not reached keeps its last answer, and a copy in logos/ with no cache
entry (the cache lost) is taken back. Each station's last good logo is noted in remembered_logos.tsv (stationuuid TAB address); when Radio Browser later
lists the station without one, a row is added to web_logos.tsv so the app still finds the copy.

Usage: clean_job.py <table.tsv.gz (rewritten with the "=" lines)> <clean cache in (may be missing)> <clean cache out> <logos folder>
Tests: python3 -m unittest test_clean_logos (in this folder).
"""
import gzip
import hashlib
import ipaddress
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import build_radio_logos as table
import clean_logos

AGENT = "PremieriumRadioLogos/1.0 (https://github.com/Wyred4Fun/premierium-radio-logos; Android TV radio app logo cleaning)"
# (2026-11-15) Raised when the cleaning changes: every picture is looked at again. (2026-11-26) 2: the middles of heavy numerals go see-through; iHeart / TuneIn logos fetched large.
CLEAN_WAY = 2
LOOK_DAYS = 180         # a picture looked at is looked at again after this long (a site may change the file behind the same address)
BAD_DAYS = 30           # not a picture / gone (404): asked again after this long
UNUSED_DAYS = 90        # an address with no copy that no logo has used for this long is forgotten
DAY = 86400
TIMEOUT = 20
WHOLE_SECONDS = 40   # a picture that takes longer than this to arrive is left for the next run
PAUSE_SAME_SITE = float(os.environ.get("PAUSE_SAME_SITE", "1.0"))
PAUSE_OTHER = 0.15
MAX_IN_A_ROW_REFUSED = 25   # this many "too many requests" from one site in a row: that site waits for the next run
NAME_LEN = 16
THUMB_WIDTH = 330


def name_for(url):
    """The clean copy's name for a logo address: the first 16 letters of its SHA-1 (as the app works it out: RadioLogos.cleanFor)."""
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:NAME_LEN]


def path_for(folder, name):
    return os.path.join(folder, name[:2], name + ".png")


WIKI_ORIGINAL = re.compile(r"^https://upload\.wikimedia\.org/wikipedia/([^/]+)/([0-9a-f])/([0-9a-f]{2})/([^?/]+)(?:\?.*)?$")
IHEART_OPS = re.compile(r"^(https://i\.iheart\.com/[^?]*\?ops=[^ ]*?)contain\((\d+),(\d+)\)(.*?)quality\((\d+)\)(.*)$")
TUNEIN_SMALL = re.compile(r"^(https://cdn-(?:profiles|radiotime-logos)\.tunein\.com/(?:s\d+/images/logo|s\d+))q(\.(?:png|jpg).*)$")
WIKI_THUMB = re.compile(r"^https://(?:upload|thumb)\.wikimedia\.org/wikipedia/([^/]+)/thumb/([0-9a-f])/([0-9a-f]{2})/([^/]+)/(\d+)px-[^?]*(?:\?.*)?$")


def fetch_address(url):
    """Where a logo is fetched from for cleaning: a Wikimedia picture as its 330 px thumbnail on thumb.wikimedia.org (an SVG as its PNG), else the address."""
    m = WIKI_ORIGINAL.match(url)
    if m and "/thumb/" not in url:
        proj, a, ab, f = m.groups()
        tail = f + (".png" if f.lower().endswith(".svg") else "")
        return "https://thumb.wikimedia.org/wikipedia/%s/thumb/%s/%s/%s/%dpx-%s" % (proj, a, ab, f, THUMB_WIDTH, tail)
    m = WIKI_THUMB.match(url)
    if m:
        proj, a, ab, f, _ = m.groups()
        tail = f + (".png" if f.lower().endswith(".svg") else "")
        return "https://thumb.wikimedia.org/wikipedia/%s/thumb/%s/%s/%s/%dpx-%s" % (proj, a, ab, f, THUMB_WIDTH, tail)
    m = IHEART_OPS.match(url)
    if m:
        # (2026-11-26) iHeart's address often asks for a 32 or 167 pixel picture (the station's small favicon); the same picture is served at 400 pixels.
        return m.group(1) + 'contain(400,400)' + m.group(4) + 'quality(90)' + m.group(6)
    m = TUNEIN_SMALL.match(url)
    if m:
        return m.group(1) + "g" + m.group(2)   # TuneIn: the small one's big twin (up to 600 pixels)
    return url


def site(url):
    try:
        return (urllib.parse.urlsplit(url).hostname or "").lower()
    except Exception:
        return ""


def expand(short):
    for k, p in table.PREFIXES:
        if short.startswith(k):
            return p + short[len(k):]
    return short


def read_table(path):
    """The table's lines: (heading, [rows as written], [logo addresses as the app has them]); old "=" lines left out."""
    head, rows, urls = "", [], []
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            if line.startswith("#"):
                head = head or line
                continue
            if line.startswith("="):
                continue
            rows.append(line)
            p = line.split("|")
            if len(p) == 4 and p[3]:
                urls.append(expand(p[3]))
    return head, rows, urls


def write_table(path, head, rows, names):
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=9) as fh:
        fh.write("\n".join([head] + rows + ["=" + n for n in sorted(names)]) + "\n")


def radio_browser_stations():
    """Radio Browser's US stations, most played first; [] when it was not reached."""
    for host in table.RADIO_BROWSER_HOSTS:
        try:
            req = urllib.request.Request("https://%s.api.radio-browser.info%s" % (host, table.RADIO_BROWSER_PATH), headers={"User-Agent": AGENT})
            with urllib.request.urlopen(req, timeout=120) as r:
                data = json.loads(r.read().decode("utf-8"))
            out = sorted((o for o in data if isinstance(o, dict)), key=lambda o: -int(o.get("clickcount") or 0))
            if any(own_logo(o) for o in out):
                return out
        except Exception as e:
            print("Radio Browser (%s) not reached (%s)" % (host, type(e).__name__))
    return []


def own_logo(station):
    """The station's own logo address in Radio Browser, or ""."""
    f = station.get("favicon") or ""
    return f if f.startswith("http") else ""


WEB_LOGOS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web_logos.tsv")


def web_logos(path=WEB_LOGOS):
    """(2026-11-29) The logo addresses web_logos.py found for internet stations Radio Browser lists without one (rows "stationuuid TAB address TAB where");
    [] when the file is not there. They are looked at and cleaned like every other address, so the app can load the clean copy."""
    try:
        with open(path, encoding="utf-8") as fh:
            rows = [line.rstrip("\r\n").split("\t") for line in fh if line.strip() and not line.startswith("#")]
    except OSError:
        return []
    return [r[1].strip() for r in rows if len(r) >= 2 and r[1].strip().startswith("http")]


REMEMBERED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "remembered_logos.tsv")
REMEMBERED_HEAD = "# stationuuid TAB logo address: each station's last good logo (clean_job.py)"


def remember(stations, cache, folder, remembered_path, web_path):
    """(2026-12-30) Notes each station's last logo that has a copy; a station now listed without a logo, with one noted and no row in web_logos.tsv, gets
    a row there (the app reads that file for such stations). Rows already there are never changed. How many rows were added."""
    kept = {}
    try:
        with open(remembered_path, encoding="utf-8") as fh:
            kept = dict(line.rstrip("\r\n").split("\t", 1) for line in fh if "\t" in line and not line.startswith("#"))
    except OSError:
        pass
    try:
        with open(web_path, encoding="utf-8") as fh:
            have = set(line.split("\t")[0] for line in fh)
    except OSError:
        have = set()
    add = []
    for o in stations:
        uuid, logo = o.get("stationuuid"), own_logo(o)
        if not uuid:
            continue
        if logo:
            e = cache.get(logo) or {}
            # a logo with no copy (dead before it was ever seen) or a blank picture leaves the earlier good one noted
            if e.get("h") and e.get("r") != "blank" and os.path.exists(path_for(folder, e["h"])) and not set("\t\r\n") & set(logo):
                kept[uuid] = logo
        elif uuid in kept and uuid not in have:
            add.append("%s\t%s\tremembered (Radio Browser dropped it)" % (uuid, kept[uuid]))
            have.add(uuid)
    with open(remembered_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join([REMEMBERED_HEAD] + ["%s\t%s" % kv for kv in sorted(kept.items())]) + "\n")
    if add:
        with open(web_path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(add) + "\n")
    return len(add)


# (2026-11-19) The verdicts whose picture is kept as it is (every picture but "bad": not one, or gone).
KEPT_AS_IS = ("transparent", "colored", "small", "blank")


def due(entry, now):
    """Whether a logo address is to be looked at (again)."""
    if not entry or entry.get("k", 0) < CLEAN_WAY:
        return True
    # (2026-11-19) A picture looked at before copies of every logo were kept: fetched again for its copy.
    if entry.get("r") in KEPT_AS_IS and not entry.get("h"):
        return True
    age = now - entry.get("t", 0)
    if entry.get("r") == "bad":
        return age > BAD_DAYS * DAY
    return age > LOOK_DAYS * DAY


class Refused(Exception):
    """The site said "too many requests" or is down for now: asked again next run."""


def web_address(url):
    """(2026-11-29) True for an http(s) address that does not name this machine or a private network by number or as "localhost"; the names of other
    hosts are not looked up here (a run asks about ten thousand)."""
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host or host == "localhost" or host.endswith(".local") or host.endswith(".internal"):
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return True


def download(url):
    """The picture's bytes; None when it is not there (404, not a picture: recorded as "bad"); Refused when the site was busy or not reached."""
    if not web_address(url):
        return None
    req = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept": "image/*,*/*;q=0.5"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            # (dry run 2026-11-15: one site trickled for nine minutes) Read in pieces, at most WHOLE_SECONDS in all.
            end = time.time() + WHOLE_SECONDS
            parts, n = [], 0
            while True:
                if time.time() > end:
                    raise Refused("too slow")
                b = r.read(65536)
                if not b:
                    break
                parts.append(b)
                n += len(b)
                if n > clean_logos.MAX_BYTES:
                    return None
            return b"".join(parts)
    except urllib.error.HTTPError as e:
        if e.code in (429, 500, 502, 503, 504):
            raise Refused(str(e.code))
        return None
    except Exception as e:
        raise Refused(type(e).__name__)


def look(url, now, entry, folder, get=download):
    """Looks at one logo: a new cache entry (a clean copy written when there is one), or None when it was not reached (the old entry stays)."""
    try:
        data = get(fetch_address(url))
        if data is None and fetch_address(url) != url and site(url) in ("i.iheart.com", "cdn-profiles.tunein.com", "cdn-radiotime-logos.tunein.com"):
            time.sleep(PAUSE_SAME_SITE)
            data = get(url)   # (2026-11-26) the larger twin of an iHeart / TuneIn address is not there for every station: the address as the app has it
    except Refused:
        return None
    if data is None:
        return {"r": "bad", "t": now, "k": CLEAN_WAY, "h": (entry or {}).get("h", "")}
    try:
        res = clean_logos.clean(data)
    except Exception as x:   # (review) a picture the tools choke on is "bad", never the end of the run
        print("could not look at %s: %s" % (url[:100], type(x).__name__))
        res = clean_logos.Result("bad", note="error")
    e = {"r": res.verdict, "t": now, "k": CLEAN_WAY, "h": ""}
    png = res.png
    if png is None and res.verdict in KEPT_AS_IS:
        try:
            png = clean_logos.as_png(data)
        except Exception as x:
            print("could not copy %s: %s" % (url[:100], type(x).__name__))
    if png:
        name = name_for(url)
        p = path_for(folder, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        old = None
        if os.path.exists(p):
            with open(p, "rb") as fh:
                old = fh.read()
        if old != png:
            with open(p + ".part", "wb") as fh:
                fh.write(png)
            os.replace(p + ".part", p)
        e["h"] = name
    elif res.verdict == "bad" and entry and entry.get("h"):
        # A picture that came back broken this once keeps its clean copy until it is looked at again.
        e["h"] = entry["h"]
    return e


def forget_unused(cache, now):
    """Addresses with no copy that no logo has used for UNUSED_DAYS leave the cache. An entry with a copy stays, so the copy stays listed."""
    for u in [u for u, e in cache.items() if not e.get("h") and now - e.get("s", e.get("t", 0)) > UNUSED_DAYS * DAY]:
        cache.pop(u, None)


def version_of(path):
    """The first 8 letters of the SHA-1 of a clean copy's bytes: the app asks for <name>.png?v=<this>, so a copy made again is fetched again."""
    with open(path, "rb") as fh:
        return hashlib.sha1(fh.read()).hexdigest()[:8]


def run(table_path, cache_in, cache_out, folder, deadline, rb=None, get=download, pause=True, stations=None, remembered=REMEMBERED, web=WEB_LOGOS):
    now = int(time.time())
    cache = {}
    if cache_in and os.path.exists(cache_in):
        try:
            with gzip.open(cache_in, "rt", encoding="utf-8") as fh:
                cache = json.load(fh)
        except Exception as e:
            sys.exit("clean cache not readable (%s): stopped - nothing written" % e)
    head, rows, table_urls = read_table(table_path)
    if stations is None:
        stations = radio_browser_stations() if rb is None else []
    rb_urls = [own_logo(o) for o in stations if own_logo(o)] if rb is None else rb
    found_urls = web_logos(web) if rb is None else []
    # Radio Browser's logos first (most played first: the ones the app shows most), then the table's, then the ones found for stations without one; each address once.
    order, seen = [], set()
    for u in rb_urls + table_urls + found_urls:
        if u not in seen:
            seen.add(u)
            order.append(u)
    # Still in use: the time is noted. (review) A clean copy already in logos/ with no cache entry (the
    # cache lost) is taken back as it is, listed, and looked at again in its turn.
    adopted = 0
    for u in order:
        if u in cache:
            cache[u]["s"] = now
        elif os.path.exists(path_for(folder, name_for(u))):
            cache[u] = {"r": "cleaned", "h": name_for(u), "t": 0, "k": CLEAN_WAY, "s": now}
            adopted += 1
    if adopted:
        print("%d clean copies taken back from logos/ (no cache entry)" % adopted)
    todo = [u for u in order if due(cache.get(u), now)]
    print("%d logo addresses (%d from Radio Browser), %d to look at" % (len(order), len(set(rb_urls)), len(todo)))
    last_at = {}
    refused = {}
    looked = cleaned = copied = missed = 0
    for u in todo:
        if time.time() > deadline:
            print("time is up: %d left for the next run" % (len(todo) - looked - missed))
            break
        s = site(fetch_address(u))
        if refused.get(s, 0) >= MAX_IN_A_ROW_REFUSED:
            missed += 1
            continue
        if pause:
            wait = (PAUSE_SAME_SITE if s in last_at else 0.0) - (time.time() - last_at.get(s, 0.0))
            time.sleep(max(PAUSE_OTHER, wait))
        if os.environ.get("SHOW_EACH"):
            print("  ", u[:110], flush=True)
        e = look(u, now, cache.get(u), folder, get)
        last_at[s] = time.time()
        if e is None:
            refused[s] = refused.get(s, 0) + 1
            missed += 1
            continue
        refused[s] = 0
        e["s"] = now
        cache[u] = e
        looked += 1
        cleaned += 1 if e.get("h") and e["r"] == "cleaned" else 0
        copied += 1 if e.get("h") and e["r"] != "cleaned" else 0
        if looked % 500 == 0:
            print("looked at %d" % looked)
    forget_unused(cache, now)
    added = remember(stations, cache, folder, remembered, web) if stations else 0
    # (review) Every copy still in use is listed, not only those of this run's lists: Radio Browser not reached keeps its logos' clean copies.
    names = set(e["h"] for e in cache.values() if e.get("h") and os.path.exists(path_for(folder, e["h"])))
    write_table(table_path, head, rows, ["%s.%s" % (n, version_of(path_for(folder, n))) for n in names])
    with gzip.open(cache_out, "wt", encoding="utf-8") as fh:
        json.dump(cache, fh, separators=(",", ":"))
    kinds = {}
    for u in seen:
        r = cache.get(u, {}).get("r")
        if r:
            kinds[r] = kinds.get(r, 0) + 1
    print("looked at %d this run (%d cleaned, %d kept as they are), %d not reached; %d copies kept, %d rows added for dropped logos; all so far: %s" % (looked, cleaned, copied, missed, len(names), added, kinds))
    return names


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    # (2026-11-19) CLEAN_UNTIL (the workflow's: its start + what the run may use) gives the cleaning all the time the table left; else CLEAN_MINUTES.
    until = os.environ.get("CLEAN_UNTIL", "")
    deadline = float(until) if until else time.time() + float(os.environ.get("CLEAN_MINUTES", "120")) * 60
    run(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], deadline)
