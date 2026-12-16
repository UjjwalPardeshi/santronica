#!/usr/bin/env python3
"""Render the hero still (images/hero-suite.webp) from the live 3D scene.

The still covers the hero slot until the live scene's first frame, then fades out over it, so the
two must match. Re-run this whenever a model, the hero composite (js/pcb/cast.js), the hero pose
(data-pcb-* on the hero slot) or the hero layout changes.

What it captures: the live render of the hero slot's fitted box (data-pcb-fit = 0.98 of the slot,
centred; see Choreo.fitFor) plus PAD of that box on every side, because perspective pushes the
nearest objects a little past the box. .pcb-poster in css/sections.css places the image on that
same padded box (--still-pad), so the still lands exactly where the live scene draws.

Needs: python3 -m pip install playwright pillow && python3 -m playwright install chromium
Usage: python3 -m http.server 8765 --bind 127.0.0.1   (from the repo root, in another shell)
       python3 tools/render-hero-still.py [--url http://127.0.0.1:8765/] [--size 1440x760]
"""
import argparse
import asyncio
import io
import json

from PIL import Image
from playwright.async_api import async_playwright

PAD = 0.1  # keep in step with --still-pad in css/sections.css
# The real GPU where there is one; SwiftShader works too, only slower.
GPU_ARGS = ["--use-angle=gl", "--enable-gpu", "--ignore-gpu-blocklist", "--disable-checker-imaging"]
SWIFTSHADER_ARGS = ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist", "--disable-checker-imaging"]
HIDE_PAGE = """
  html, body { background: transparent !important; }
  body > :not(#pcbStage) { visibility: hidden !important; }
  .pcb-stage { opacity: 1 !important; transition: none !important; }
"""


async def render(url, width, height, out, swiftshader, pad, quality):
    async with async_playwright() as p:
        browser = await p.chromium.launch(args=SWIFTSHADER_ARGS if swiftshader else GPU_ARGS)
        page = await (await browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=2)).new_page()
        await page.goto(url + ("&" if "?" in url else "?") + "pcbposter", wait_until="load")
        await page.wait_for_function("window.SantronicaPCB && window.SantronicaPCB.ready", timeout=180000)
        await page.evaluate("window.scrollTo(0, 0)")
        await page.wait_for_timeout(1500)
        info = await page.evaluate("Promise.resolve(window.SantronicaPCB.snap()).then((i) => { window.SantronicaPCB.freeze(true); return i; })")
        fit = next(f for f in info["fits"] if f["name"] == "hero")
        await page.add_style_tag(content=HIDE_PAGE)
        await page.wait_for_timeout(300)
        w, h = fit["w"] * (1 + 2 * pad), fit["h"] * (1 + 2 * pad)
        clip = {"x": fit["cx"] - w / 2, "y": fit["cy"] - h / 2, "width": w, "height": h}
        png = await page.screenshot(clip=clip, omit_background=True)
        await browser.close()
    img = Image.open(io.BytesIO(png)).convert("RGBA")
    alpha = img.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    img.save(out, "WEBP", quality=quality, method=6)
    print(json.dumps({"out": out, "size": img.size, "fit": fit, "objectsBox": alpha, "mode": info.get("mode")}))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--url", default="http://127.0.0.1:8765/")
    ap.add_argument("--size", default="1440x760", help="viewport, CSS px (rendered at 2x)")
    ap.add_argument("--out", default="images/hero-suite.webp")
    ap.add_argument("--pad", type=float, default=PAD)
    ap.add_argument("--quality", type=int, default=82)
    ap.add_argument("--swiftshader", action="store_true", help="no GPU: software WebGL")
    a = ap.parse_args()
    width, height = (int(v) for v in a.size.lower().split("x"))
    asyncio.run(render(a.url, width, height, a.out, a.swiftshader, a.pad, a.quality))


if __name__ == "__main__":
    main()
