#!/usr/bin/env python3
"""Render the still images of the 3D objects (images/stills/*.webp) from the live scene.

Every 3D slot on the page shows a still of its object until the live scene is ready, and the live
scene takes over from the still it appears under, so the two must match exactly. A still is seen
with a camera (distance and axis, in widths of the object's fitted box); after the take-over the
live scene eases from that camera to the window's own. So that the ease is slight in any window,
each slot has a still per LAYOUT (desktop, tablet, phone), each seen as that kind of window sees it,
and the browser picks one with <picture> media queries. This script:

  1. measures every slot in each layout's reference window and works out its camera there;
  2. writes each slot's <picture> (a <source> per layout, the desktop still as the <img>), each
     with its camera (data-pcb-camera="distance x y"), which js/pcb/slots.js reads from whichever
     one the browser shows;
  3. renders each still with the live pipeline (?pcbposter: no float or tilt, the slot's still
     camera), cropped to the object's fitted box plus a margin on every side: as much as the
     objects reach past that box in any of the slot's stills (perspective pushes the nearest
     ones out), rounded up (--still-pad, written on the <img>);
  4. fills in each image's size and ?v= (bumped only when it changed beyond GPU noise), and writes
     a fingerprint of everything the stills depend on to tools/stills.lock.json.

Re-run it after changing anything the stills depend on: the 3D code (js/pcb, js/vendor/three), the
fonts, a slot's data-pcb-* attributes or the palette. `--check` (no browser needed, run on every
push by .github/workflows/stills.yml) fails when the stills are out of date.

Needs: python3 -m pip install playwright pillow && python3 -m playwright install chromium
Usage: python3 -m http.server 8765 --bind 127.0.0.1   (from the repo root, in another shell)
       python3 tools/render-stills.py [--url http://127.0.0.1:8765/]
       python3 tools/render-stills.py --check
"""
import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path
from typing import NamedTuple, Optional

ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "index.html"
LOCK = ROOT / "tools" / "stills.lock.json"
STILLS = ROOT / "images" / "stills"


class Layout(NamedTuple):
    name: str             # file suffix ("" for the default still)
    width: int            # reference window, CSS px
    height: int
    media: Optional[str]  # the media query that picks this layout's stills; None: the <img>


# Most specific first: the browser takes the first <source> whose media matches. Reference windows
# are typical inner sizes (browser bars excluded). Below 1025 px the page is one column
# (css/sections.css), and only some slots show.
LAYOUTS = (
    Layout("narrow", 390, 760, "(max-width: 600px)"),     # phone, upright
    Layout("medium", 820, 1000, "(max-width: 1024px)"),   # tablet, upright; phone on its side
    Layout("", 1440, 760, None),                          # desktop
)
DSF = 2                    # stills render at 2x
CAPTURE_PAD = 0.3          # each shot covers this much around the fitted box (fractions of it)...
MIN_PAD, PAD_STEP, PAD_MARGIN = 0.05, 0.05, 0.02  # ...and is cropped to what the objects reach, plus PAD_MARGIN, rounded up
FOV = 24                   # js/pcb/scene.js
QUALITY = 82
# Two renders of an unchanged scene can differ by GPU noise in the shading (same silhouette, a few
# levels of colour along edges). A new render within these limits of the image on disk keeps that
# file, and so its ?v= and every visitor's cached copy. Edited text or a palette change is far above.
NOISE_ALPHA, NOISE_MAX, NOISE_MEAN = 8, 40, 0.5
RENDER = (f"capture={CAPTURE_PAD} pad={MIN_PAD}+{PAD_STEP}n margin={PAD_MARGIN} dsf={DSF} fov={FOV} webp={QUALITY} layouts="
          + ",".join(f"{l.name or 'default'}:{l.width}x{l.height}:{l.media}" for l in LAYOUTS))  # part of the fingerprint

GPU_ARGS = ["--use-angle=gl", "--enable-gpu", "--ignore-gpu-blocklist", "--disable-checker-imaging"]
SWIFTSHADER_ARGS = ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist", "--disable-checker-imaging"]
HIDE_PAGE = """
  html, body { background: transparent !important; }
  body > :not(#pcbStage) { visibility: hidden !important; }
  .pcb-stage { opacity: 1 !important; transition: none !important; }
"""
NO_STILL_CAMERAS = """document.addEventListener('DOMContentLoaded', () => {
  for (const el of document.querySelectorAll('[data-pcb-camera]')) el.removeAttribute('data-pcb-camera'); });"""
SLOT_TAG = re.compile(r'<div class="pcb-slot"[^>]*\bdata-pcb-slot="([^"]+)"[^>]*>')


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def still_key(slot: str, layout: Layout) -> str:
    return f"{slot}-{layout.name}" if layout.name else slot


# ------------------------------------------------------------------ fingerprint
def slot_attributes(html: str) -> list:
    """Each slot's data-pcb-* attributes and the stage palette: the page inputs of the stills."""
    out = []
    for m in SLOT_TAG.finditer(html):
        out.append(sorted(re.findall(r'\b(data-pcb-[a-z-]+)="([^"]*)"', m.group(0))))
    stage = re.search(r'<div[^>]*id="pcbStage"[^>]*>', html)
    out.append(re.findall(r'\bdata-pcb-palette="([^"]*)"', stage.group(0)) if stage else [])
    return out


def fingerprint() -> str:
    """sha256 of the render settings, the 3D code, the fonts and the slots' attributes. Paths are
    POSIX and text line endings normalised, so a checkout on any OS gives the same value."""
    h = hashlib.sha256(RENDER.encode())
    files = sorted([*ROOT.glob("js/pcb/**/*.js"), *ROOT.glob("js/vendor/three/**/*.js"), *ROOT.glob("fonts/*.woff2")])
    for f in files:
        data = f.read_bytes()
        if f.suffix == ".js":
            data = data.replace(b"\r\n", b"\n")
        h.update(f.relative_to(ROOT).as_posix().encode())
        h.update(data)
    h.update(json.dumps(slot_attributes(read(INDEX))).encode())
    return h.hexdigest()


def check() -> int:
    if not LOCK.exists():
        print("tools/stills.lock.json is missing: run python3 tools/render-stills.py")
        return 1
    lock = json.loads(read(LOCK))
    if lock.get("fingerprint") != fingerprint():
        print("The 3D stills are out of date: something they depend on changed (js/pcb, js/vendor/three,")
        print("fonts, or a slot's data-pcb-* attributes). Re-render them: python3 tools/render-stills.py")
        return 1
    missing = [s for s, v in lock.get("stills", {}).items() if not (ROOT / v["file"]).exists()]
    if missing:
        print("Missing still images: " + ", ".join(missing))
        return 1
    print(f"stills up to date ({len(lock.get('stills', {}))} images)")
    return 0


# ------------------------------------------------------------------ page edits
def poster_markup(slot: str, fit: str, stills: dict) -> str:
    """The slot's <picture>: a <source> per layout it shows in, the default still as the <img>."""
    def cam(s):
        return " ".join(f"{v:.3f}" for v in s["camera"])
    sources = []
    for layout in LAYOUTS:
        s = stills.get(still_key(slot, layout))
        if s and layout.media:
            sources.append(f'<source media="{layout.media}" srcset="{s["file"]}?v={s["version"]}" '
                           f'width="{s["size"][0]}" height="{s["size"][1]}" data-pcb-camera="{cam(s)}">')
    s = stills[slot]
    load = 'fetchpriority="high"' if slot == "hero" else 'loading="lazy"'
    img = (f'<img class="pcb-poster" data-still="{slot}" data-pcb-camera="{cam(s)}" src="{s["file"]}?v={s["version"]}" '
           f'alt="" width="{s["size"][0]}" height="{s["size"][1]}" style="--fit:{fit};--still-pad:{s["pad"]}" {load} decoding="async">')
    return f"<picture>{''.join(sources)}{img}</picture>"


def write_posters(html: str, fits: dict, stills: dict) -> str:
    for slot, fit in fits.items():
        if slot not in stills:
            continue
        markup = poster_markup(slot, fit, stills)
        pattern = re.compile(r'(<div class="pcb-slot"[^>]*\bdata-pcb-slot="' + re.escape(slot) + r'"[^>]*>)(.*?)(</div>)', re.S)
        html, n = pattern.subn(lambda m: m.group(1) + markup + m.group(3), html, count=1)
        if n != 1:
            raise SystemExit(f"slot {slot} not found in index.html")
    return html


# ------------------------------------------------------------------ render
async def measure(p, url, args, layout: Layout):
    """Fitted boxes (document px) of the slots shown in this layout's window, seen by the window's own
    camera (the stills' cameras are taken off the page first, so a run never depends on the last)."""
    browser = await p.chromium.launch(args=args)
    page = await (await browser.new_context(viewport={"width": layout.width, "height": layout.height})).new_page()
    await page.add_init_script(NO_STILL_CAMERAS)
    await page.goto(url, wait_until="load")
    await page.wait_for_function("window.SantronicaPCB && window.SantronicaPCB.ready", timeout=300000)
    info = await page.evaluate("window.scrollTo(0, 0); window.SantronicaPCB.snap()")
    fit_attr = await page.evaluate("Object.fromEntries([...document.querySelectorAll('[data-pcb-slot]')].map((el) => [el.dataset.pcbSlot, el.dataset.pcbFit || '0.9']))")
    await browser.close()
    return {f["name"]: f for f in info["fits"]}, fit_attr


def cameras_for(fits: dict, layout: Layout) -> dict:
    """Each slot's still camera: the layout window's own view of it (the hero as the page loads, a
    section's object resting at the middle of the screen), so the ease from the still's camera to
    the window's own after the take-over is slight."""
    natural = layout.height / (2 * math.tan(math.radians(FOV / 2)))
    cams = {}
    for name, f in fits.items():
        F = f["w"]
        x = (f["cx"] - layout.width / 2) / F
        y = (f["cy"] - layout.height / 2) / F if name == "hero" else 0.0
        cams[name] = [round(natural / F, 3), round(x, 3), round(y, 3)]
    return cams


async def render_layout(p, url, args, layout: Layout):
    browser = await p.chromium.launch(args=args)
    ctx = await browser.new_context(viewport={"width": layout.width, "height": layout.height}, device_scale_factor=DSF)
    page = await ctx.new_page()
    await page.goto(url + ("&" if "?" in url else "?") + "pcbposter", wait_until="load")
    await page.wait_for_function("window.SantronicaPCB && window.SantronicaPCB.ready", timeout=300000)
    await page.add_style_tag(content=HIDE_PAGE)
    out = {}
    slots = await page.evaluate("""() => [...document.querySelectorAll('[data-pcb-slot]')].map((el) => { const r = el.getBoundingClientRect();
      return { name: el.dataset.pcbSlot, cy: r.top + scrollY + r.height / 2, w: r.width }; }).filter((s) => s.w > 2)""")
    for s in slots:
        out[s["name"]] = await shoot(page, s, layout)
    await browser.close()
    return out


async def shoot(page, slot: dict, layout: Layout) -> dict:
    """The slot's object, resting in it, shot over its fitted box plus CAPTURE_PAD of it on every
    side (cropped later, see crop()). The window grows taller if that doesn't fit (the hero on a
    phone runs past the bottom as the page loads): a still is the object seen by its camera relative
    to that box, whatever the window. Where it runs past the window's sides (a full-width slot on a
    phone), the live canvas, which is the window, draws nothing either: that part stays clear."""
    from PIL import Image  # only needed when rendering
    import io
    height = layout.height
    await page.set_viewport_size({"width": layout.width, "height": height})
    for _ in range(4):
        y = 0 if slot["name"] == "hero" else max(0, slot["cy"] - height / 2)
        await page.evaluate(f"window.scrollTo(0, {y})")
        await page.wait_for_timeout(1200)
        y = await page.evaluate("window.scrollY")  # the page may not scroll quite that far
        info = await page.evaluate("Promise.resolve(window.SantronicaPCB.snap()).then((i) => { window.SantronicaPCB.freeze(true); return i; })")
        if info["activePair"] != [slot["name"]] and slot["name"] not in (info["activePair"] or []):
            raise SystemExit(f"{slot['name']}: the object is not resting in its slot at y={y} ({info['activePair']})")
        fit = next(f for f in info["fits"] if f["name"] == slot["name"])
        w, h = fit["w"] * (1 + 2 * CAPTURE_PAD), fit["h"] * (1 + 2 * CAPTURE_PAD)
        x0, y0 = fit["cx"] - w / 2, fit["cy"] - y - h / 2
        if y0 >= 0 and y0 + h <= height:
            break
        await page.evaluate("window.SantronicaPCB.freeze(false)")
        height = math.ceil(max(height, y0 + h, h) + 2)
        await page.set_viewport_size({"width": layout.width, "height": height})
        # the slots may move as the window grows (svh units): measure the slot again
        slot = {**slot, "cy": await page.evaluate(f"(() => {{ const r = document.querySelector('[data-pcb-slot=\"{slot['name']}\"]').getBoundingClientRect(); return r.top + scrollY + r.height / 2; }})()")}
    else:
        raise SystemExit(f"{slot['name']}: its still doesn't fit a window {height} px tall")
    await page.wait_for_timeout(300)
    vx0, vx1 = max(0.0, x0), min(layout.width, x0 + w)
    png = await page.screenshot(clip={"x": vx0, "y": y0, "width": vx1 - vx0, "height": h}, omit_background=True)
    await page.evaluate("window.SantronicaPCB.freeze(false)")
    shot = Image.open(io.BytesIO(png)).convert("RGBA")
    img = Image.new("RGBA", (round(w * DSF), shot.height), (0, 0, 0, 0))
    img.paste(shot, (round((vx0 - x0) * DSF), 0))
    b = shot.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    leaves = bool(b) and ((vx0 > x0 and b[0] == 0) or (vx1 < x0 + w and b[2] >= shot.width))
    return {"image": img, "fw": fit["w"] * DSF, "fh": fit["h"] * DSF, "leaves_window": leaves}


def reach(shot: dict) -> float:
    """How far the objects reach past the fitted box (fractions of it), the most on any side."""
    img, fw, fh = shot["image"], shot["fw"], shot["fh"]
    b = img.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox()
    if not b:
        return 0.0
    left, top = (img.width - fw) / 2, (img.height - fh) / 2
    return max((left - b[0]) / fw, (top - b[1]) / fh, (b[2] - left - fw) / fw, (b[3] - top - fh) / fh, 0.0)


def crop(shot: dict, pad: float) -> bytes:
    """The shot cut down to the fitted box plus `pad` of it on every side, as WebP."""
    import io
    img, fw, fh = shot["image"], shot["fw"], shot["fh"]
    w, h = round(fw * (1 + 2 * pad)), round(fh * (1 + 2 * pad))
    left, top = round((img.width - w) / 2), round((img.height - h) / 2)
    buf = io.BytesIO()
    img.crop((left, top, left + w, top + h)).save(buf, "WEBP", quality=QUALITY, method=6)
    return buf.getvalue()


def looks_same(path: Path, new: bytes) -> bool:
    """True if the image at `path` and the new render differ only by GPU noise (see NOISE_*)."""
    import io
    from PIL import Image, ImageChops, ImageStat
    if not path.exists():
        return False
    a, b = Image.open(path).convert("RGBA"), Image.open(io.BytesIO(new)).convert("RGBA")
    if a.size != b.size:
        return False
    d = ImageChops.difference(a, b)
    worst = [hi for _, hi in d.getextrema()]
    return worst[3] <= NOISE_ALPHA and max(worst[:3]) <= NOISE_MAX and max(ImageStat.Stat(d).mean) <= NOISE_MEAN


async def render(url: str, swiftshader: bool) -> None:
    from playwright.async_api import async_playwright
    args = SWIFTSHADER_ARGS if swiftshader else GPU_ARGS
    old = json.loads(read(LOCK)).get("stills", {}) if LOCK.exists() else {}
    async with async_playwright() as p:
        # Every still's camera first, written onto the page: ?pcbposter renders each slot with the
        # camera of the still the browser picks at that window size.
        plan, fit_attr = {}, {}
        for layout in LAYOUTS:
            fits, fit_attr = await measure(p, url, args, layout)
            for slot, camera in cameras_for(fits, layout).items():
                key = still_key(slot, layout)
                prev = old.get(key, {})
                plan[key] = {"file": f"images/stills/{key}.webp", "version": prev.get("version", 1),
                             "size": prev.get("size", [1, 1]), "pad": prev.get("pad", 0.1), "camera": camera, "slot": slot}
        if any(slot not in plan for slot in {v["slot"] for v in plan.values()}):
            raise SystemExit("every slot shown in a smaller layout must also show on desktop")
        write(INDEX, write_posters(read(INDEX), fit_attr, plan))
        shots = {}
        for layout in LAYOUTS:
            for slot, shot in (await render_layout(p, url, args, layout)).items():
                shots[still_key(slot, layout)] = shot
    # One margin per slot (the <img> styles every <source> of its <picture>): the most its objects
    # reach past the fitted box in any layout, plus PAD_MARGIN, rounded up to PAD_STEP.
    pads = {}
    for key, shot in shots.items():
        slot = plan[key]["slot"]
        pads[slot] = max(pads.get(slot, 0.0), reach(shot))
    for slot, r in pads.items():
        if r > CAPTURE_PAD - PAD_MARGIN:
            raise SystemExit(f"{slot}: its objects reach {r:.2f} past the fitted box; raise CAPTURE_PAD")
        pads[slot] = round(max(MIN_PAD, math.ceil(round((r + PAD_MARGIN) / PAD_STEP, 6)) * PAD_STEP), 3)
    STILLS.mkdir(parents=True, exist_ok=True)
    stills = {}
    for key, shot in shots.items():
        entry, pad = plan[key], pads[plan[key]["slot"]]
        data = crop(shot, pad)
        path = ROOT / entry["file"]
        changed = not looks_same(path, data)
        version = (old.get(key, {}).get("version", 0) + 1) if changed else old.get(key, {}).get("version", 1)
        if changed:
            path.write_bytes(data)
        from PIL import Image
        import io
        size = list(Image.open(io.BytesIO(data)).size)
        stills[key] = {"file": entry["file"], "version": version, "size": size, "pad": pad, "camera": entry["camera"]}
        print(f"{key:20s} {size[0]}x{size[1]} pad {pad:.2f} {len(data) // 1024} KB v{version}{' (changed)' if changed else ''}"
              f"{'  WARNING: an object leaves the window' if shot['leaves_window'] else ''}")
    stale = sorted(set(plan) - set(stills))
    if stale:
        raise SystemExit("not rendered (object not resting in its slot?): " + ", ".join(stale))
    write(INDEX, write_posters(read(INDEX), fit_attr, stills))
    write(LOCK, json.dumps({"fingerprint": fingerprint(), "render": RENDER, "stills": stills}, indent=2) + "\n")
    print("index.html and tools/stills.lock.json updated")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--url", default="http://127.0.0.1:8765/")
    ap.add_argument("--check", action="store_true", help="only check the stills are up to date (no browser)")
    ap.add_argument("--swiftshader", action="store_true", help="no GPU: software WebGL")
    a = ap.parse_args()
    if a.check:
        sys.exit(check())
    import asyncio
    asyncio.run(render(a.url, a.swiftshader))


if __name__ == "__main__":
    main()
