"""Open web pages in a real Chrome and save the picture candidates that could be a station's logo.

(2026-12-23) Some station sites refuse the plain downloads of the other scripts here (connection reset, 403) but open for a normal browser. This is that
browser: the real Google Chrome, windowed on a virtual screen (xvfb), with its normal identity, one page at a time, a pause between pages. It is a
looker, not a decider: it only saves what the page offers (the address of its share picture, its icons, the pictures called logo, the pictures in its
header) and writes a list; a person (or Claude) looks at every picture before one goes into web_logos.tsv.

    python browser_fetch.py <requests.tsv> <out dir>

requests.tsv: one line per page, "<id> TAB <address>" (lines starting with # and empty lines are skipped). An address that is itself a picture is saved
as it is. Per id the folder <out>/<id>/ gets the pictures (cand_1.png ...) and <out>/manifest.json the list: page address, final address, title,
the answer code, any error, and per picture where it came from, its size and its own address. Nothing here solves a captcha or logs in anywhere: a
page that asks for one is written down as blocked.
"""
import io
import json
import os
import re
import sys
import time
from urllib.parse import urljoin, urlparse

MIN_SIDE = 96          # smaller pictures are icons, not logos
MAX_BYTES = 6_000_000
MAX_KEPT = 4           # pictures kept per page
PAUSE = 3.0            # seconds between pages

# Runs in the page: every picture address the page offers, with where it was found.
COLLECT_JS = r"""
() => {
  const out = [];
  const add = (u, where, w, h) => { if (u) out.push({u: u, where: where, w: w || 0, h: h || 0}); };
  for (const sel of ['meta[property="og:image"]', 'meta[property="og:image:secure_url"]', 'meta[name="twitter:image"]', 'meta[name="twitter:image:src"]'])
    for (const m of document.querySelectorAll(sel)) add(m.content, sel.replace(/meta\[|\]/g, ''));
  for (const l of document.querySelectorAll('link[rel*="icon"]')) add(l.href, 'link ' + l.rel);
  const seen = new Set();
  for (const img of document.querySelectorAll('img')) {
    const u = img.currentSrc || img.src;
    if (!u || seen.has(u)) continue;
    seen.add(u);
    const tag = (u + ' ' + (img.alt || '') + ' ' + (img.className || '') + ' ' + (img.id || '')).toLowerCase();
    const inHeader = !!img.closest('header, nav, [class*="logo" i], [id*="logo" i], [class*="brand" i]');
    if (tag.includes('logo') || inHeader || img.naturalWidth >= 200)
      add(u, (tag.includes('logo') ? 'img logo' : inHeader ? 'img header' : 'img big'), img.naturalWidth, img.naturalHeight);
    if (out.length > 60) break;
  }
  return {title: document.title, items: out, text: (document.body ? document.body.innerText : '').slice(0, 400)};
}
"""

BLOCK_WORDS = re.compile(r"captcha|verify you are human|access denied|are you a robot|unusual traffic", re.I)


def ext_of(content_type, url):
    ct = (content_type or "").split(";")[0].strip().lower()
    table = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif", "image/svg+xml": "svg",
             "image/x-icon": "ico", "image/vnd.microsoft.icon": "ico", "image/avif": "avif"}
    if ct in table:
        return table[ct]
    m = re.search(r"\.(png|jpe?g|webp|gif|svg)(?:$|\?)", url, re.I)
    return m.group(1).lower().replace("jpeg", "jpg") if m else None


def size_of(data, ext):
    """(width, height) of a picture, or None when it can't be read; svg and ico count as big enough."""
    if ext == "svg":
        return (MIN_SIDE, MIN_SIDE)
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            return im.size
    except Exception:
        return None


def fetch_picture(ctx, url, referer):
    r = ctx.request.get(url, headers={"Referer": referer}, timeout=30000)
    if r.status != 200:
        return None, "HTTP %d" % r.status
    data = r.body()
    if len(data) > MAX_BYTES or not data:
        return None, "empty or over %d bytes" % MAX_BYTES
    ext = ext_of(r.headers.get("content-type"), url)
    if not ext:
        return None, "not a picture (%s)" % r.headers.get("content-type")
    return (data, ext), None


def one_page(ctx, page, pid, address, out_dir):
    rec = {"page": address, "final": None, "title": None, "status": None, "error": None, "blocked": False, "files": []}
    folder = os.path.join(out_dir, pid)
    os.makedirs(folder, exist_ok=True)
    try:
        # An address that is itself a picture is saved as it is.
        if re.search(r"\.(png|jpe?g|webp|gif|svg)(?:$|\?)", address, re.I):
            got, err = fetch_picture(ctx, address, address)
            if got:
                data, ext = got
                path = "cand_1." + ext
                open(os.path.join(folder, path), "wb").write(data)
                wh = size_of(data, ext)
                rec["files"].append({"file": path, "from": "address", "src": address, "w": wh[0] if wh else 0, "h": wh[1] if wh else 0, "bytes": len(data)})
                rec["status"] = 200
                return rec
            rec["error"] = err
        resp = page.goto(address, wait_until="domcontentloaded", timeout=30000)
        rec["status"] = resp.status if resp else None
        page.wait_for_timeout(4000)
        rec["final"] = page.url
        info = page.evaluate(COLLECT_JS)
        rec["title"] = info.get("title")
        if (rec["status"] in (401, 403, 429)) or BLOCK_WORDS.search((info.get("title") or "") + " " + (info.get("text") or "")):
            rec["blocked"] = True
        seen, n = set(), 0
        # The page's own share picture first, then the ones called logo, the header's, the big ones, and the little icons last.
        order = lambda it: 0 if it["where"].startswith(("property", "name")) else {"img logo": 1, "img header": 2, "img big": 3}.get(it["where"], 4)
        for it in sorted(info["items"], key=order):
            src = urljoin(page.url, it["u"])
            if not src.startswith("http") or src in seen:
                continue
            seen.add(src)
            if n >= MAX_KEPT:
                break
            try:
                got, err = fetch_picture(ctx, src, page.url)
            except Exception as e:  # one bad picture never stops the page
                got, err = None, str(e)[:100]
            if not got:
                continue
            data, ext = got
            wh = size_of(data, ext)
            if not wh or min(wh) < MIN_SIDE:
                continue
            n += 1
            path = "cand_%d.%s" % (n, ext)
            open(os.path.join(folder, path), "wb").write(data)
            rec["files"].append({"file": path, "from": it["where"], "src": src, "w": wh[0], "h": wh[1], "bytes": len(data)})
    except Exception as e:
        rec["error"] = (rec["error"] + "; " if rec["error"] else "") + str(e).split("\n")[0][:200]
    return rec


def read_requests(path):
    rows = []
    for line in open(path, encoding="utf-8"):
        line = line.rstrip("\n")
        if not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 2 or not re.fullmatch(r"[A-Za-z0-9_.-]+", parts[0]) or not urlparse(parts[1].strip()).scheme.startswith("http"):
            print("skipped line (want: id TAB http address): %r" % line[:80])
            continue
        rows.append((parts[0], parts[1].strip()))
    return rows


def main(requests_path, out_dir):
    from playwright.sync_api import sync_playwright
    rows = read_requests(requests_path)
    os.makedirs(out_dir, exist_ok=True)
    manifest = {}
    with sync_playwright() as p:
        # The real Chrome, windowed (on the virtual screen), its normal identity - no tricks.
        browser = p.chromium.launch(channel="chrome", headless=False)
        ctx = browser.new_context(viewport={"width": 1366, "height": 900}, locale="en-US")
        page = ctx.new_page()
        for i, (pid, address) in enumerate(rows):
            if i:
                time.sleep(PAUSE)
            manifest[pid] = one_page(ctx, page, pid, address, out_dir)
            m = manifest[pid]
            print("%-38s status=%s files=%d blocked=%s %s" % (pid, m["status"], len(m["files"]), m["blocked"], m["error"] or ""))
            # Written after every page, so a run that is stopped early still leaves what it has.
            json.dump(manifest, open(os.path.join(out_dir, "manifest.json"), "w"), indent=1)
        browser.close()


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
