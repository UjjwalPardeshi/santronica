#!/usr/bin/env python3
"""SEO and answer-engine checks for the Santronica site. Standard library only, no browser.

  python3 tools/seo-check.py                          check the files in this repository
  python3 tools/seo-check.py --base https://santronica.com   check what the live site serves

It fails (exit 1, one line per problem) when a change would hurt how search engines and AI answer
engines index, understand or quote the page:
  - index.html: one <h1>; title 30-60 characters; meta description 120-160; canonical and og:url
    are https://santronica.com/; the robots meta never blocks indexing or snippets; og:image and
    twitter:image exist at their stated size; every <img> has alt, width and height; every #link
    has a target.
  - JSON-LD: parses; every {"@id": ...} reference is defined; Organization, WebSite, WebPage and
    FAQPage nodes exist; no invented facts (address, telephone, sameAs, ratings, prices: the site
    states none); urls are absolute, on santronica.com, without #fragments, and point at files that
    exist; WebPage name/description equal the <title> and meta description; FAQPage questions and
    answers equal the visible FAQ, in order.
  - sitemap.xml lists exactly https://santronica.com/ with a valid, not-future lastmod.
  - robots.txt keeps the Sitemap line and never disallows the whole site.
  - No retired facts (the brochure's gmail address, "US and India", "5 people") anywhere.
  - The IndexNow key file (32 hex characters + .txt at the root) holds exactly its own key.
  - 404.html stays noindex, loads the same ?v= asset versions as index.html, and its /#links exist.
  - manifest.webmanifest parses and its icons exist.
"""
import argparse
import datetime as dt
import json
import re
import struct
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

CANONICAL = "https://santronica.com/"
ORIGIN = "https://santronica.com"
KEY_FILE = re.compile(r"^[0-9a-f]{32}\.txt$")
TITLE_LEN, DESCRIPTION_LEN = (30, 60), (120, 160)
REQUIRED_TYPES = ("Organization", "WebSite", "WebPage", "FAQPage")
# Facts the site does not state. Add one only together with the visible page text that states it.
INVENTED = ("address", "telephone", "faxNumber", "foundingDate", "sameAs", "aggregateRating",
            "review", "priceRange", "geo", "openingHours", "openingHoursSpecification")
RETIRED = ("gmail.com", "US and India", "5 people", "5-people", "team of 5", "founded in")
BLOCKING = re.compile(r"\b(noindex|none|nosnippet|max-snippet:\s*0\b|max-snippet:\s*[1-9]\d?\b)", re.I)
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
URL_KEYS = ("url", "contentUrl")


# ---------- reading the site ----------

class LocalFiles:
    """The site as files in a folder (the repository, or a test copy)."""

    def __init__(self, root):
        self.root = Path(root)

    def blob(self, path):
        p = self.root / path.lstrip("/")
        return p.read_bytes() if p.is_file() else None

    def text(self, path):
        data = self.blob(path)
        return data.decode("utf-8") if data is not None else None

    def key_names(self):
        return sorted(p.name for p in self.root.iterdir() if KEY_FILE.match(p.name))


class LiveSite(LocalFiles):
    """The site as served at base; the IndexNow key name comes from the repository.

    A 404 means the file is missing (for 404.html, a made-up path must return the 404 page). Any
    other failure is retried, then reported as "could not fetch" (in fetch_errors), never as missing.
    """

    def __init__(self, base, repo, urlopen=urllib.request.urlopen, sleep=time.sleep):
        super().__init__(repo)
        self.base, self.urlopen, self.sleep = base.rstrip("/"), urlopen, sleep
        self.fetch_errors = []

    def blob(self, path):
        missing_page = path == "404.html"
        url = self.base + ("/__seo-check-missing__" if missing_page else "/" + path.lstrip("/"))
        req = urllib.request.Request(url, headers={"User-Agent": "santronica-seo-check/1.0"})
        last = None
        for attempt in range(3):
            try:
                with self.urlopen(req, timeout=20) as r:
                    return r.read()
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return e.read() if missing_page else None
                last = f"HTTP {e.code}"
                if e.code < 500 and e.code != 429:
                    break
            except (urllib.error.URLError, OSError) as e:
                last = str(getattr(e, "reason", e))
            if attempt < 2:
                self.sleep(5)
        self.fetch_errors.append(f"could not fetch {url}: {last}")
        return None


# ---------- a small DOM ----------

class Node:
    def __init__(self, tag, attrs, parent):
        # A valueless attribute (<a href>) comes through as None: store "" so string methods work.
        self.tag, self.parent, self.children = tag, parent, []
        self.attrs = {k: v or "" for k, v in attrs}

    def text(self):
        return "".join(c if isinstance(c, str) else c.text() for c in self.children)

    def walk(self):
        for c in self.children:
            if isinstance(c, Node):
                yield c
                yield from c.walk()

    def find_all(self, tag, **attrs):
        return [n for n in self.walk() if n.tag == tag and all(n.attrs.get(k.rstrip("_")) == v for k, v in attrs.items())]


class TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = self.cur = Node("#root", {}, None)

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.cur)
        self.cur.children.append(node)
        if tag not in VOID:
            self.cur = node

    def handle_endtag(self, tag):
        n = self.cur
        while n is not self.root and n.tag != tag:
            n = n.parent
        if n is not self.root:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.children.append(data)


def parse(html):
    b = TreeBuilder()
    b.feed(html)
    b.close()
    return b.root


def squash(s):
    return re.sub(r"\s+", " ", s.replace("\u00a0", " ")).strip()


def meta(doc, **attrs):
    tags = doc.find_all("meta", **attrs)
    return tags[0].attrs.get("content") if tags else None


# ---------- images ----------

def image_size(data):
    """(width, height) of a PNG or JPEG (the formats every link-preview service reads), else None."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", data[16:24])
        if data[:2] == b"\xff\xd8":
            return jpeg_size(data)
    except struct.error:
        return None
    return None


def jpeg_size(data):
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            return None
        if data[i + 1] == 0xFF:  # fill byte before a marker
            i += 1
            continue
        marker, length = data[i + 1], struct.unpack(">H", data[i + 2:i + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h
        i += 2 + length
    return None


def site_path(url):
    """The path of a santronica.com URL, or None for another host."""
    if not url.startswith(ORIGIN + "/"):
        return None
    return url[len(ORIGIN) + 1:].split("?")[0]


# ---------- index.html ----------

def check_head(doc, files):
    out = []
    h1 = doc.find_all("h1")
    if len(h1) != 1:
        out.append(f"index.html: want exactly one <h1>, found {len(h1)}")
    titles = doc.find_all("title")
    title = squash(titles[0].text()) if titles else ""
    if not TITLE_LEN[0] <= len(title) <= TITLE_LEN[1]:
        out.append(f"index.html: title is {len(title)} characters, want {TITLE_LEN[0]}-{TITLE_LEN[1]}: {title!r}")
    desc = meta(doc, name="description") or ""
    if not DESCRIPTION_LEN[0] <= len(desc) <= DESCRIPTION_LEN[1]:
        out.append(f"index.html: meta description is {len(desc)} characters, want {DESCRIPTION_LEN[0]}-{DESCRIPTION_LEN[1]}")
    canon = [l.attrs.get("href") for l in doc.find_all("link", rel="canonical")]
    if canon != [CANONICAL]:
        out.append(f"index.html: canonical is {canon}, want [{CANONICAL!r}]")
    if meta(doc, property="og:url") != CANONICAL:
        out.append(f"index.html: og:url must be {CANONICAL}")
    for m in doc.find_all("meta"):
        if m.attrs.get("name", "").lower() in ("robots", "googlebot", "bingbot") and BLOCKING.search(m.attrs.get("content", "")):
            out.append(f"index.html: robots meta blocks indexing or snippets: {m.attrs.get('content')!r}")
    for key in ("og:title", "og:description"):
        if not meta(doc, property=key):
            out.append(f"index.html: {key} is missing")
    out += check_share_image(doc, files)
    out += check_images_and_links(doc)
    return out


def check_share_image(doc, files):
    out, og = [], meta(doc, property="og:image") or ""
    if (meta(doc, name="twitter:image") or "") != og:
        out.append("index.html: twitter:image must be the same file as og:image")
    path = site_path(og)
    data = files.blob(path) if path else None
    if data is None:
        return out + [f"index.html: og:image {og!r} is not a file on {ORIGIN}"]
    want = (meta(doc, property="og:image:width"), meta(doc, property="og:image:height"))
    got = image_size(data)
    if not got or (str(got[0]), str(got[1])) != want:
        out.append(f"index.html: og:image must be a JPEG or PNG of og:image:width x height {want}, it is {got or 'neither'}")
    if not meta(doc, property="og:image:alt"):
        out.append("index.html: og:image:alt is missing")
    return out


def check_images_and_links(doc):
    out = []
    for img in doc.find_all("img"):
        missing = [a for a in ("alt", "width", "height") if a not in img.attrs]
        if missing:
            out.append(f"index.html: <img src={img.attrs.get('src')!r}> has no {', '.join(missing)}")
    ids = {n.attrs["id"] for n in doc.walk() if "id" in n.attrs}
    for a in doc.find_all("a"):
        href = a.attrs.get("href", "")
        if href.startswith("#") and len(href) > 1 and href[1:] not in ids:
            out.append(f"index.html: link {href} has no element with that id")
    return out


# ---------- JSON-LD ----------

def jsonld_nodes(doc):
    """(nodes defined, references used, problems) across every ld+json block."""
    defined, refs, out = {}, set(), []
    for i, s in enumerate(doc.find_all("script", type="application/ld+json"), 1):
        try:
            data = json.loads(s.text())
        except ValueError as e:
            out.append(f"JSON-LD block {i} is not valid JSON: {e}")
            continue
        for obj in walk_json(data):
            if set(obj) == {"@id"}:
                refs.add(obj["@id"])
            elif "@id" in obj:
                if obj["@id"] in defined:
                    out.append(f"JSON-LD defines {obj['@id']} twice")
                defined[obj["@id"]] = obj
            elif "@type" in obj:
                defined[f"(anonymous {obj['@type']} {len(defined)})"] = obj
    return defined, refs, out


def walk_json(x):
    if isinstance(x, dict):
        yield x
        for v in x.values():
            yield from walk_json(v)
    elif isinstance(x, list):
        for v in x:
            yield from walk_json(v)


def check_jsonld(doc, files):
    defined, refs, out = jsonld_nodes(doc)
    if out:
        return out
    out += [f"JSON-LD references @id {r} that no node defines" for r in sorted(refs - set(defined))]
    by_type = {}
    for node in defined.values():
        types = node.get("@type") or []
        for t in types if isinstance(types, list) else [types]:
            by_type.setdefault(t, []).append(node)
    out += [f"JSON-LD has no {t} node" for t in REQUIRED_TYPES if t not in by_type]
    for node in defined.values():
        out += [f"JSON-LD {node_name(node)} has {k!r}: the site states no such fact" for k in INVENTED if k in node]
        out += check_jsonld_urls(node, files)
    out += check_webpage(doc, by_type.get("WebPage", []))
    out += check_faq(doc, by_type.get("FAQPage", []))
    org = (by_type.get("Organization") or [{}])[0]
    if org.get("email") and f"mailto:{org['email']}" not in {a.attrs.get("href") for a in doc.find_all("a")}:
        out.append(f"JSON-LD Organization email {org['email']} is not on the page")
    return out


def node_name(node):
    return str(node.get("@type") or node.get("@id") or "node")


def check_jsonld_urls(node, files):
    out = []
    for key in URL_KEYS:
        url = node.get(key)
        if not isinstance(url, str):
            continue
        if "#" in url:
            out.append(f"JSON-LD {node_name(node)} {key} {url} has a #fragment: use the page URL, fragments only in @id")
        path = site_path(url)
        if path is None:
            out.append(f"JSON-LD {node_name(node)} {key} {url} is not on {ORIGIN}")
        elif path and files.blob(path) is None:
            out.append(f"JSON-LD {node_name(node)} {key} {url} points to a missing file")
    return out


def check_webpage(doc, pages):
    if not pages:
        return []
    page, out = pages[0], []
    title = squash(doc.find_all("title")[0].text()) if doc.find_all("title") else ""
    if page.get("name") != title:
        out.append(f"JSON-LD WebPage name {page.get('name')!r} differs from <title> {title!r}")
    if page.get("description") != meta(doc, name="description"):
        out.append("JSON-LD WebPage description differs from the meta description")
    if page.get("url") != CANONICAL:
        out.append(f"JSON-LD WebPage url must be {CANONICAL}")
    return out


def visible_faq(doc):
    sections = [s for s in doc.find_all("section") if s.attrs.get("id") == "faq"]
    if not sections:
        return []
    pairs = []
    for d in sections[0].find_all("details"):
        summary = d.find_all("summary")
        answer = [n for n in d.find_all("div") if "faq-answer" in n.attrs.get("class", "").split()]
        pairs.append((squash(summary[0].text()) if summary else "", squash(answer[0].text()) if answer else ""))
    return pairs


def check_faq(doc, faqs):
    shown = visible_faq(doc)
    if not faqs:
        return ["FAQ: the page shows questions but has no FAQPage JSON-LD"] if shown else []
    marked = [(squash(q.get("name", "")), squash(q.get("acceptedAnswer", {}).get("text", "")))
              for q in faqs[0].get("mainEntity", [])]
    if not shown:
        return ["FAQ: FAQPage JSON-LD exists but the page shows no #faq questions (marked-up content must be visible)"]
    if len(marked) != len(shown):
        return [f"FAQ: JSON-LD has {len(marked)} questions, the page shows {len(shown)}"]
    out = []
    for i, (m, s) in enumerate(zip(marked, shown), 1):
        if m[0] != s[0]:
            out.append(f"FAQ: question {i} differs: JSON-LD {m[0]!r}, page {s[0]!r}")
        if m[1] != s[1]:
            out.append(f"FAQ: answer {i} ({s[0]!r}) differs between JSON-LD and the page")
    return out


# ---------- other files ----------

def check_sitemap(files):
    text = files.text("sitemap.xml")
    if text is None:
        return ["sitemap.xml is missing"]
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        return [f"sitemap.xml is not valid XML: {e}"]
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    locs = [squash(l.text or "") for l in root.findall("s:url/s:loc", ns)]
    out = [] if locs == [CANONICAL] else [f"sitemap.xml must list exactly {CANONICAL}, it lists {locs}"]
    for lm in root.findall("s:url/s:lastmod", ns):
        out += check_lastmod(squash(lm.text or ""))
    return out


def check_lastmod(value):
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(T\d{2}:\d{2}(:\d{2})?(\.\d+)?(Z|[+-]\d{2}:\d{2}))?", value)
    try:
        day = dt.date.fromisoformat(m.group(1)) if m else None
    except ValueError:
        day = None
    if day is None:
        return [f"sitemap.xml lastmod {value!r} is not a W3C date (YYYY-MM-DD)"]
    if day > dt.datetime.now(dt.timezone.utc).date() + dt.timedelta(days=1):
        return [f"sitemap.xml lastmod {value} is in the future"]
    return []


def check_robots(files):
    text = files.text("robots.txt")
    if text is None:
        return ["robots.txt is missing"]
    out = []
    if f"Sitemap: {ORIGIN}/sitemap.xml" not in text:
        out.append(f"robots.txt: the 'Sitemap: {ORIGIN}/sitemap.xml' line is missing")
    for line in text.splitlines():
        field, _, value = line.partition(":")
        if field.strip().lower() == "disallow" and value.split("#")[0].strip() in ("/", "/*"):
            out.append(f"robots.txt disallows the whole site: {line.strip()!r}")
    return out


def check_retired(files):
    out = []
    for name in ("index.html", "404.html", "llms.txt"):
        text = (files.text(name) or "").lower()
        out += [f"{name} contains {s!r}, a retired or invented fact" for s in RETIRED if s.lower() in text]
    if "admin@santronica.com" not in (files.text("llms.txt") or ""):
        out.append("llms.txt does not give the contact address admin@santronica.com")
    return out


def check_indexnow(files):
    names = files.key_names()
    if len(names) != 1:
        return [f"IndexNow: want exactly one key file (32 hex characters + .txt) at the root, found {names}"]
    key = names[0][:-4]
    body = files.text(names[0])
    if body is None:
        return [f"IndexNow: {names[0]} is not served"]
    if body.strip() != key or body.strip("\n") != body.strip():
        return [f"IndexNow: {names[0]} must contain exactly its key {key}"]
    return []


def asset_versions(html):
    return dict(re.findall(r'(?:href|src)="/?((?:css|js)/[\w.-]+)\?v=(\d+)"', html))


def check_404(files, index_doc, index_html):
    html = files.text("404.html")
    if html is None:
        return ["404.html is missing"]
    doc, out = parse(html), []
    if "noindex" not in (meta(doc, name="robots") or ""):
        out.append("404.html must keep <meta name=\"robots\" content=\"noindex\">")
    mine, theirs = asset_versions(html), asset_versions(index_html)
    for path, v in sorted(mine.items()):
        if path in theirs and theirs[path] != v:
            out.append(f"404.html loads {path}?v={v} but index.html loads {path}?v={theirs[path]}")
    ids = {n.attrs["id"] for n in index_doc.walk() if "id" in n.attrs}
    for a in doc.find_all("a"):
        href = a.attrs.get("href", "")
        if href.startswith("/#") and href[2:] not in ids:
            out.append(f"404.html links {href}, which is not a section of index.html")
    return out


def check_manifest(files):
    try:
        m = json.loads(files.text("manifest.webmanifest") or "")
    except ValueError as e:
        return [f"manifest.webmanifest is not valid JSON: {e}"]
    out = [] if m.get("name") else ["manifest.webmanifest has no name"]
    for icon in m.get("icons", []):
        if files.blob(icon.get("src", "")) is None:
            out.append(f"manifest.webmanifest icon {icon.get('src')} is missing")
    return out


def check(files):
    html = files.text("index.html")
    if html is None:
        return getattr(files, "fetch_errors", []) or ["index.html is missing"]
    doc = parse(html)
    found = (check_head(doc, files) + check_jsonld(doc, files) + check_sitemap(files) + check_robots(files)
             + check_retired(files) + check_indexnow(files) + check_404(files, doc, html) + check_manifest(files))
    return getattr(files, "fetch_errors", []) + found


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", help="check the site served here (e.g. https://santronica.com) instead of the files")
    args = ap.parse_args()
    repo = Path(__file__).resolve().parent.parent
    files = LiveSite(args.base, repo) if args.base else LocalFiles(repo)
    found = check(files)
    for p in found:
        print("FAIL", p)
    print(f"{'FAIL' if found else 'PASS'}: {len(found)} problem(s) in {args.base or repo}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
