#!/usr/bin/env python3
"""Render images/og-card.jpg, the 1200x630 link-preview card (og:image and twitter:image).

  python3 tools/og-card.py

The card shows the wordmark, the hero eyebrow and headline (read from index.html, so the card
says what the page says) and the hero render, on the site's flat light ground. Run it again when
the hero headline, eyebrow or hero image changes. Fonts and image are inlined, so no server is
needed. Needs: python3 -m pip install playwright pillow && python3 -m playwright install chromium

Social sites cache previews by URL: if you change the card a lot, save it under a new name and
point og:image, twitter:image and images/README.md at it.
"""
import base64
import html
import io
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "images" / "og-card.jpg"
SIZE = (1200, 630)

TEMPLATE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><style>
@font-face {{ font-family: "Geist"; src: url("{geist}") format("woff2"); font-weight: 100 900; }}
@font-face {{ font-family: "Geist Mono"; src: url("{mono}") format("woff2"); font-weight: 100 900; }}
html, body {{ margin: 0; }}
body {{ width: 1200px; height: 630px; background: #F6F7F8; color: #121417; font-family: "Geist", sans-serif;
  overflow: hidden; position: relative; -webkit-font-smoothing: antialiased; }}
.copy {{ position: absolute; left: 72px; top: 64px; bottom: 64px; width: 520px; display: flex; flex-direction: column; }}
.brand {{ font-weight: 600; letter-spacing: 0.14em; font-size: 22px; }}
.eyebrow {{ margin-top: auto; margin-bottom: 22px; font-family: "Geist Mono", monospace; font-size: 17px; font-weight: 450; color: #5E656D; }}
h1 {{ margin: 0; font-size: 60px; line-height: 1.04; letter-spacing: -0.045em; font-weight: 600; text-wrap: balance; }}
.url {{ margin-top: auto; font-family: "Geist Mono", monospace; font-size: 17px; color: #5E656D; }}
.art {{ position: absolute; right: 28px; top: 50%; width: 600px; transform: translateY(-50%); }}
.art img {{ display: block; width: 100%; height: auto; }}
</style></head><body>
<div class="copy">
  <div class="brand">SANTRONICA</div>
  <div class="eyebrow">{eyebrow}</div>
  <h1>{headline}</h1>
  <div class="url">santronica.com</div>
</div>
<div class="art"><img src="{hero}" alt=""></div>
</body></html>"""


def data_uri(path, mime):
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def page_text(pattern, page):
    m = re.search(pattern, page, re.S)
    if not m:
        sys.exit(f"og-card: {pattern!r} not found in index.html")
    return html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).replace("\u00a0", " ").strip()


def card_html():
    page = (ROOT / "index.html").read_text(encoding="utf-8")
    return TEMPLATE.format(
        geist=data_uri(ROOT / "fonts" / "geist-variable.woff2", "font/woff2"),
        mono=data_uri(ROOT / "fonts" / "geist-mono-variable.woff2", "font/woff2"),
        hero=data_uri(ROOT / "images" / "objects" / "hero-1600.webp", "image/webp"),
        eyebrow=html.escape(page_text(r'<p class="hero-eyebrow[^"]*">(.*?)</p>', page)),
        headline=html.escape(page_text(r"<h1[^>]*>(.*?)</h1>", page)),
    )


def main():
    from PIL import Image
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": SIZE[0], "height": SIZE[1]}, device_scale_factor=1)
            page.set_content(card_html(), wait_until="load")
            page.evaluate("document.fonts.ready.then(() => document.fonts.size)")
            if not page.evaluate("[...document.fonts].every(f => f.status === 'loaded')"):
                sys.exit("og-card: a font did not load")
            png = page.screenshot(type="png")
        finally:
            browser.close()
    img = Image.open(io.BytesIO(png)).convert("RGB")
    if img.size != SIZE:
        sys.exit(f"og-card: rendered {img.size}, want {SIZE}")
    img.save(OUT, "JPEG", quality=88, optimize=True, progressive=True, subsampling="4:2:0")
    print(f"wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size // 1024} kB)")


if __name__ == "__main__":
    main()
