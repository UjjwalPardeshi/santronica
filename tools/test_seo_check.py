"""Tests for tools/seo-check.py: python3 tools/test_seo_check.py

Each test copies the site's text files into a temporary folder (binary assets are linked, not
copied), breaks one rule, and checks that seo-check reports it. test_repo_passes is the
integration test: the repository itself must pass every check.
"""
import importlib.util
import io
import os
import re
import shutil
import struct
import tempfile
import urllib.error
import unittest
import zlib
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("seo_check", ROOT / "tools" / "seo-check.py")
seo = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(seo)

TEXT_FILES = ["index.html", "404.html", "robots.txt", "sitemap.xml", "llms.txt", "manifest.webmanifest"]
LINKED = ["images", "fonts", "css", "js", "favicon.ico", "icon.svg", "icon-192.png", "icon-512.png", "apple-touch-icon.png"]


def key_files(root):
    return [p.name for p in root.iterdir() if seo.KEY_FILE.match(p.name)]


@contextmanager
def site():
    """A disposable copy of the site whose text files can be edited freely."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for name in TEXT_FILES + key_files(ROOT):
            shutil.copyfile(ROOT / name, tmp / name)
        for name in LINKED:
            os.symlink(ROOT / name, tmp / name)
        yield tmp


def edit(path, pattern, repl, count=1):
    text = path.read_text(encoding="utf-8")
    new, n = re.subn(pattern, repl, text, count=count, flags=re.S)
    assert n, f"test setup: {pattern!r} not found in {path.name}"
    path.write_text(new, encoding="utf-8")


def problems(root):
    return seo.check(seo.LocalFiles(root))


class RepoTest(unittest.TestCase):
    def test_repo_passes(self):
        self.assertEqual(problems(ROOT), [])

    def test_copy_passes(self):
        with site() as tmp:
            self.assertEqual(problems(tmp), [])


class BreakOneRuleTest(unittest.TestCase):
    def assertReports(self, tmp, needle):
        found = problems(tmp)
        self.assertTrue(any(needle in p for p in found), f"no problem mentioning {needle!r} in {found}")

    def test_two_h1(self):
        with site() as tmp:
            edit(tmp / "index.html", r"</h1>", "</h1><h1>Second</h1>")
            self.assertReports(tmp, "<h1>")

    def test_title_too_long(self):
        with site() as tmp:
            edit(tmp / "index.html", r"<title>.*?</title>", "<title>" + "x" * 70 + "</title>")
            self.assertReports(tmp, "title")

    def test_description_too_short(self):
        with site() as tmp:
            edit(tmp / "index.html", r'(<meta name="description" content=")[^"]*', r"\1Too short.")
            self.assertReports(tmp, "meta description")

    def test_canonical_wrong(self):
        with site() as tmp:
            edit(tmp / "index.html", r'(<link rel="canonical" href=")[^"]*', r"\1https://www.santronica.com/")
            self.assertReports(tmp, "canonical")

    def test_robots_meta_noindex(self):
        with site() as tmp:
            edit(tmp / "index.html", r'(<meta name="robots" content=")', r"\1noindex, ")
            self.assertReports(tmp, "robots meta")

    def test_robots_meta_nosnippet(self):
        with site() as tmp:
            edit(tmp / "index.html", r'(<meta name="robots" content=")[^"]*', r"\1max-snippet:0")
            self.assertReports(tmp, "robots meta")

    def test_og_image_missing(self):
        with site() as tmp:
            edit(tmp / "index.html", r'(<meta property="og:image" content=")[^"]*', r"\1https://santronica.com/images/nope.jpg")
            self.assertReports(tmp, "og:image")

    def test_og_image_wrong_size(self):
        with site() as tmp:
            edit(tmp / "index.html", r'(<meta property="og:image:width" content=")\d+', r"\g<1>1000")
            self.assertReports(tmp, "og:image")

    def test_broken_anchor(self):
        with site() as tmp:
            edit(tmp / "index.html", r'<a href="#why">', '<a href="#nope">')
            self.assertReports(tmp, "#nope")

    def test_img_without_alt(self):
        with site() as tmp:
            edit(tmp / "index.html", r'(<img [^>]*?) alt="[^"]*"', r"\1")
            self.assertReports(tmp, "alt")

    def test_jsonld_not_json(self):
        with site() as tmp:
            edit(tmp / "index.html", r'("@context": "https://schema.org",)', r"\1,")
            self.assertReports(tmp, "JSON-LD")

    def test_jsonld_dangling_reference(self):
        with site() as tmp:
            edit(tmp / "index.html", r'"publisher": \{ "@id": "https://santronica.com/#organization" \}',
                 '"publisher": { "@id": "https://santronica.com/#nobody" }')
            self.assertReports(tmp, "#nobody")

    def test_jsonld_invented_fact(self):
        with site() as tmp:
            edit(tmp / "index.html", r'("email": "admin@santronica.com",)', r'\1 "telephone": "+1 555 0100",')
            self.assertReports(tmp, "telephone")

    def test_jsonld_fragment_url(self):
        with site() as tmp:
            edit(tmp / "index.html", r'("@type": "WebPage",\s*"@id": "https://santronica.com/#webpage",\s*"url": ")https://santronica.com/',
                 r"\1https://santronica.com/#top")
            self.assertReports(tmp, "fragment")

    def test_webpage_name_differs_from_title(self):
        with site() as tmp:
            edit(tmp / "index.html", r"<title>(.*?)</title>", r"<title>\1 Extra</title>")
            self.assertReports(tmp, "WebPage")

    def test_faq_question_differs(self):
        with site() as tmp:
            edit(tmp / "index.html", r"<summary>.*?</summary>", "<summary>A different question?</summary>")
            self.assertReports(tmp, "FAQ")

    def test_faq_answer_differs(self):
        with site() as tmp:
            edit(tmp / "index.html", r'(<div class="faq-answer"><p>)(.*?)(</p>)', r"\1Changed answer.\3")
            self.assertReports(tmp, "FAQ")

    def test_faq_item_missing(self):
        with site() as tmp:
            edit(tmp / "index.html", r'<details class="faq-item">.*?</details>\s*', "")
            self.assertReports(tmp, "FAQ")

    def test_sitemap_wrong_loc(self):
        with site() as tmp:
            edit(tmp / "sitemap.xml", r"<loc>[^<]*</loc>", "<loc>https://santronica.com/#services</loc>")
            self.assertReports(tmp, "sitemap.xml")

    def test_sitemap_bad_lastmod(self):
        with site() as tmp:
            edit(tmp / "sitemap.xml", r"<lastmod>[^<]*</lastmod>", "<lastmod>30/12/2026</lastmod>")
            self.assertReports(tmp, "lastmod")

    def test_sitemap_future_lastmod(self):
        with site() as tmp:
            edit(tmp / "sitemap.xml", r"<lastmod>[^<]*</lastmod>", "<lastmod>2999-01-01</lastmod>")
            self.assertReports(tmp, "lastmod")

    def test_sitemap_not_xml(self):
        with site() as tmp:
            edit(tmp / "sitemap.xml", r"</urlset>", "")
            self.assertReports(tmp, "sitemap.xml")

    def test_robots_txt_disallow_all(self):
        with site() as tmp:
            edit(tmp / "robots.txt", r"Allow: /", "Disallow: /")
            self.assertReports(tmp, "robots.txt")

    def test_robots_txt_no_sitemap(self):
        with site() as tmp:
            edit(tmp / "robots.txt", r"Sitemap: \S+", "")
            self.assertReports(tmp, "Sitemap")

    def test_banned_string(self):
        with site() as tmp:
            edit(tmp / "llms.txt", r"admin@santronica\.com", "someone@gmail.com")
            self.assertReports(tmp, "gmail.com")

    def test_indexnow_key_content(self):
        with site() as tmp:
            (name,) = key_files(tmp)
            (tmp / name).write_text("not-the-key", encoding="utf-8")
            self.assertReports(tmp, "IndexNow")

    def test_indexnow_key_missing(self):
        with site() as tmp:
            for name in key_files(tmp):
                (tmp / name).unlink()
            self.assertReports(tmp, "IndexNow")

    def test_404_indexable(self):
        with site() as tmp:
            edit(tmp / "404.html", r'<meta name="robots" content="noindex">', "")
            self.assertReports(tmp, "404.html")

    def test_404_css_version_drift(self):
        with site() as tmp:
            edit(tmp / "404.html", r"(layout\.css\?v=)\d+", r"\g<1>999")
            self.assertReports(tmp, "?v=")

    def test_404_dead_section_link(self):
        with site() as tmp:
            edit(tmp / "404.html", r'href="/#why"', 'href="/#gone"')
            self.assertReports(tmp, "/#gone")

    def test_manifest_not_json(self):
        with site() as tmp:
            edit(tmp / "manifest.webmanifest", r"\}\s*$", "")
            self.assertReports(tmp, "manifest")

    def test_og_image_webp_rejected(self):
        # Not every link-preview service reads WebP: the share card must be a JPEG or PNG.
        with site() as tmp:
            edit(tmp / "index.html", r'(<meta property="og:image" content=")[^"]*', r"\1https://santronica.com/images/objects/hero-640.webp")
            edit(tmp / "index.html", r'(<meta name="twitter:image" content=")[^"]*', r"\1https://santronica.com/images/objects/hero-640.webp")
            self.assertReports(tmp, "og:image")


class RobustnessTest(unittest.TestCase):
    """Unusual but valid input must give problem lines (or none), never a traceback."""

    def test_jsonld_node_without_type(self):
        with site() as tmp:
            edit(tmp / "index.html", r'("@graph": \[)', r'\1 { "@id": "https://santronica.com/#extra", "name": "Extra" },')
            self.assertEqual(problems(tmp), [])

    def test_valueless_attributes(self):
        with site() as tmp:
            edit(tmp / "index.html", r"(<head>)", r"\1<meta name>")
            edit(tmp / "index.html", r"(<main id=\"main\">)", r"\1<a href>x</a>")
            self.assertEqual(problems(tmp), [])

    def test_live_site_unreachable(self):
        def down(req, timeout=None):
            raise urllib.error.URLError("name resolution failed")
        files = seo.LiveSite("https://santronica.com", ROOT, urlopen=down, sleep=lambda s: None)
        found = seo.check(files)
        self.assertTrue(any("could not fetch https://santronica.com/index.html" in p for p in found), found)

    def test_live_site_server_error_is_not_reported_as_missing(self):
        def broken(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 503, "unavailable", {}, io.BytesIO(b""))
        files = seo.LiveSite("https://santronica.com", ROOT, urlopen=broken, sleep=lambda s: None)
        self.assertIsNone(files.blob("robots.txt"))
        self.assertEqual(files.fetch_errors, ["could not fetch https://santronica.com/robots.txt: HTTP 503"])


class ImageSizeTest(unittest.TestCase):
    def write(self, data):
        fd, name = tempfile.mkstemp()
        os.write(fd, data)
        os.close(fd)
        self.addCleanup(os.unlink, name)
        return Path(name).read_bytes()

    def test_png(self):
        ihdr = struct.pack(">IIBBBBB", 123, 45, 8, 2, 0, 0, 0)
        png = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr + struct.pack(">I", zlib.crc32(b"IHDR" + ihdr))
        self.assertEqual(seo.image_size(self.write(png)), (123, 45))

    def test_jpeg(self):
        sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, 630, 1200, 1) + b"\x01\x11\x00"
        jpg = b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 4) + b"\x00\x00" + sof + b"\xff\xd9"
        self.assertEqual(seo.image_size(self.write(jpg)), (1200, 630))

    def test_unknown(self):
        self.assertIsNone(seo.image_size(b"GIF89a"))

    def test_webp_is_not_a_share_format(self):
        self.assertIsNone(seo.image_size((ROOT / "images" / "objects" / "hero-640.webp").read_bytes()))

    def test_truncated(self):
        self.assertIsNone(seo.image_size(b"\x89PNG\r\n\x1a\n\x00\x00"))
        self.assertIsNone(seo.image_size(b"\xff\xd8\xff\xc0\x00\x11\x08"))

    def test_jpeg_fill_bytes(self):
        sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, 20, 30, 1) + b"\x01\x11\x00"
        self.assertEqual(seo.image_size(b"\xff\xd8\xff\xff" + sof), (30, 20))

    def test_real_files(self):
        self.assertEqual(seo.image_size((ROOT / "icon-512.png").read_bytes()), (512, 512))


if __name__ == "__main__":
    unittest.main()
