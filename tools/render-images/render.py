#!/usr/bin/env python3
"""Render the site's object images (images/objects/*.webp) from the 3D models in js/pcb.

Each 3D object on the page is a static, path-traced image: the procedural models in js/pcb (board,
chip, field device, laptop, phone, and the hero line-up of them in js/pcb/cast.js) are rendered
offline by tools/render-images/ (three-gpu-pathtracer in headless Chromium, on the GPU) with a
studio light and a soft shadow on an invisible floor, into images with a clear background, then
saved as WebP at the widths each slot needs (its <img srcset> in index.html).

Serve the repo first, from its root:   python3 -m http.server 8781 --bind 127.0.0.1
  python3 tools/render-images/render.py                 render every image (about an hour on an iGPU)
  python3 tools/render-images/render.py --only hero,why render some
  python3 tools/render-images/render.py --preview hero  quick raster look + a check that no part of a
                                                        line-up covers another (seconds)
  python3 tools/render-images/render.py --audit         geometry check of every model
  python3 tools/render-images/render.py --quick --only why   test look: few samples, half size, writes nothing
  python3 tools/render-images/render.py --markup        rewrite the slot <img> tags in index.html from the lock
  python3 tools/render-images/render.py --check         images rendered from today's inputs, files intact,
                                                        index.html showing them? (no browser; CI)
The renderer loads three-gpu-pathtracer / three-mesh-bvh from cdn.jsdelivr.net (pinned versions in
index.html), so rendering needs a network connection. Needs: pip install playwright pillow numpy.
"""
import argparse
import base64
import hashlib
import inspect
import io
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
INDEX = ROOT / "index.html"
OUT = ROOT / "images" / "objects"
MASTERS = Path("/tmp/santronica-renders")  # full-size renders (not committed)
LOCK = Path(__file__).resolve().parent / "images.lock.json"
GPU = ["--use-angle=gl", "--enable-gpu", "--ignore-gpu-blocklist", "--disable-checker-imaging"]

HERO = (640, 960, 1280, 1600)      # hero: phones at 2-3x up to tablets and desktop at 2x
STAGE = (480, 720, 960, 1280)      # sections that also show on phones and tablets
SIDE = (400, 640, 800)             # sections that only show on desktop (a ~400 px slot)

# One image per slot. Poses: q = Rz(rz) Ry(ry) Rx(rx) Ry_local(spin) (js/pcb/pose.js); the floor turns
# with the model and sits under it (a line-up's parts stand on y = 0); rx is how far the camera looks
# down onto it.
JOBS = {
    "hero":         dict(composite="suite", pose=dict(rx=22, spin=-10, ry=0, rz=0), widths=HERO, master=2000),
    "why":          dict(model="chip", pose=dict(rx=60, spin=-22, ry=0, rz=0), widths=SIDE, master=1100),
    "services":     dict(model="pcb", pose=dict(rx=30, spin=-30, ry=0, rz=0), explode=1, widths=STAGE, master=1600),
    "software":     dict(composite="duo", pose=dict(rx=16, spin=-18, ry=0, rz=0), widths=STAGE, master=1600),
    "industries":   dict(model="device", pose=dict(rx=84, spin=0, ry=-26, rz=0), widths=SIDE, master=1100),
    "showcase":     dict(model="pcb", pose=dict(rx=40, spin=26, ry=0, rz=0), widths=STAGE, master=1600),
    "deliverables": dict(model="pcb", pose=dict(rx=64, spin=-12, ry=0, rz=0), widths=SIDE, master=1100),
    "process":      dict(model="chip", pose=dict(rx=30, spin=18, ry=0, rz=0), explode=1, widths=SIDE, master=1100),
}
# How each image sits in its slot on the page (not part of the images: changing these only rewrites
# index.html, with --markup). fit: the image's box as a share of the slot (the images carry a clear
# margin and their shadow, so a little over 1 keeps the objects as large as the slot allows);
# kind: which slot layout it has (SLOT_CSS), which sets its <img sizes>.
SLOTS = {
    "hero":         dict(fit=1.06, kind="hero", eager=True,
                         alt="A laptop and a phone showing a web and a mobile app, with a field device, a circuit board and an FPGA chip: Santronica's hardware and software, side by side"),
    "why":          dict(fit=0.86, kind="side"),
    "services":     dict(fit=1.02, kind="stage"),
    "software":     dict(fit=1.02, kind="stage"),
    "industries":   dict(fit=0.92, kind="side"),
    "showcase":     dict(fit=0.96, kind="stage"),
    "deliverables": dict(fit=0.92, kind="side"),
    "process":      dict(fit=0.9, kind="side"),
}
# The slots' boxes as css/sections.css lays them out, for <img sizes>: the width each image is drawn
# at, which is fit x the box, narrowed to the image's aspect by object-fit: contain.
#   hero:  phones and tablets (<= 1024 px) full container width, clamp(...) tall; desktop the hero
#          grid's 1.05fr column of min(1200px, ...) less its 40 px gap, clamp(...) tall
#   stage: like the hero up to 1024 px; on desktop a heading slot
#   side:  desktop only, the heading grid's 0.9fr column (of a 980 px container less its 56 px gap,
#          1400 px from 2560 px wide); its height follows the heading, which sizes cannot know
SLOT_CSS = dict(
    phone_w="100vw - 32px", phone_h="clamp(200px, min(62vw, 50vh), 420px)",
    hero_w="(min(1200px, 100vw - 44px) - 40px) * 0.512", hero_h="clamp(360px, min(42vw, 100vh - 150px), 620px)",
    head_w=0.45 * (980 - 56), head_w_wide=0.45 * (1400 - 56),
)
SPP = dict(O=320, A=96, B=96)       # samples per pixel: object pass, the two floor passes
SCREENS = 1.25                      # screen glow (laptop, phone, LCD) relative to the models' own
WEBP = dict(quality=90, alpha_quality=100, method=6)
TEX_RES = 2048                      # texture size: the tracer packs every texture at 2048


# ------------------------------------------------------------------ inputs and lock
def fingerprint() -> str:
    """Everything the images are made from: the models, the renderer (not audit.js, which only checks
    geometry), this file's settings and the code that turns a render into the files."""
    here = Path(__file__).resolve().parent
    h = hashlib.sha256()
    files = sorted([*ROOT.glob("js/pcb/**/*.js"), *ROOT.glob("js/vendor/three/**/*.js"), *ROOT.glob("fonts/*.woff2"),
                    *(f for f in here.glob("*.js") if f.name != "audit.js"), here / "index.html"])
    for f in files:
        data = f.read_bytes()
        if f.suffix in (".js", ".html"):
            data = data.replace(b"\r\n", b"\n")
        h.update(f.relative_to(ROOT).as_posix().encode())
        h.update(data)
    h.update(json.dumps([JOBS, SPP, SCREENS, WEBP, TEX_RES], sort_keys=True).encode())
    for fn in (job_for, premultiplied_resize, export):
        h.update(inspect.getsource(fn).encode())
    return h.hexdigest()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def expected_files(name: str) -> list[str]:
    return [f"images/objects/{name}-{w}.webp" for w in JOBS[name]["widths"]]


def check() -> int:
    """Every image rendered from today's inputs, its files intact, and index.html showing exactly them."""
    if not LOCK.exists():
        print("tools/render-images/images.lock.json is missing: run tools/render-images/render.py")
        return 1
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    images, fp, html, problems = lock.get("images", {}), fingerprint(), INDEX.read_text(encoding="utf-8"), []
    for name in JOBS:
        entry = images.get(name)
        if not entry:
            problems.append(f"{name}: never rendered")
            continue
        if entry.get("inputs") != fp:
            problems.append(f"{name}: rendered from older models, renderer or settings")
        files = entry.get("files", {})
        if sorted(files) != sorted(expected_files(name)):
            problems.append(f"{name}: its files are not the widths its job asks for")
        for rel, digest in files.items():
            if not (ROOT / rel).exists():
                problems.append(f"{rel}: missing")
            elif sha256(ROOT / rel) != digest:
                problems.append(f"{rel}: changed since it was rendered")
        if img_tag(name, entry) not in html:
            problems.append(f"{name}: index.html does not show this render (run render.py --markup)")
    problems += [f"{name}: in the lock but no job makes it" for name in images if name not in JOBS]
    known = {rel for e in images.values() for rel in e.get("files", {})}
    problems += [f"images/objects/{f.name}: not made by any job" for f in sorted(OUT.glob("*")) if f"images/objects/{f.name}" not in known]
    if problems:
        print("The object images are out of date:\n  " + "\n  ".join(problems))
        print("Re-render: python3 tools/render-images/render.py   (or --only NAME,... for the ones listed)")
        return 1
    print(f"object images up to date ({len(known)} files)")
    return 0


# ------------------------------------------------------------------ browser
def open_page(p, url):
    b = p.chromium.launch(args=GPU)
    pg = b.new_page(viewport={"width": 800, "height": 600})
    pg.on("console", lambda m: print("  [page]", m.text, flush=True) if m.type in ("error", "warning") and not any(s in m.text.lower() for s in ("deprecat", "has been renamed")) else None)
    pg.on("pageerror", lambda e: print("  [pageerror]", e, flush=True))
    pg.goto(url)
    pg.wait_for_function("window.__ready === true", timeout=120000)
    return b, pg


def job_for(name: str, parts=None) -> dict:
    j = {k: v for k, v in JOBS[name].items() if k not in ("widths", "master")}
    j.update(name=name, screens=SCREENS)
    if parts is not None:
        j["parts"] = parts
    return j


# ------------------------------------------------------------------ preview and overlap check
def preview(url: str, name: str, parts_json: str | None, gap: int, out: Path) -> int:
    import numpy as np
    from PIL import Image
    from playwright.sync_api import sync_playwright
    parts = json.loads(parts_json) if parts_json else None
    with sync_playwright() as p:
        b, pg = open_page(p, url)
        res = pg.evaluate("job => window.previewJob(job)", job_for(name, parts))
        b.close()
    out.mkdir(parents=True, exist_ok=True)
    Image.open(io.BytesIO(base64.b64decode(res["preview"]))).save(out / f"{name}-preview.png")
    masks = {k: np.asarray(Image.open(io.BytesIO(base64.b64decode(v))).convert("RGBA"))[..., 3] > 16 for k, v in res["masks"].items()}
    print(f"preview: {out / (name + '-preview.png')}")
    if not masks:
        return 0
    # Grow each silhouette by `gap` px (of a 900 px frame): parts must keep that much clear space.
    def grow(m, r):
        g = m.copy()
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if dx * dx + dy * dy <= r * r:
                    g |= np.roll(np.roll(m, dy, 0), dx, 1)
        return g
    grown = {k: grow(v, gap) for k, v in masks.items()}
    names, bad = list(masks), 0
    for i, a in enumerate(names):
        for c in names[i + 1:]:
            touch = int((grown[a] & masks[c]).sum() + (masks[a] & grown[c]).sum())
            cover = int((masks[a] & masks[c]).sum())
            if touch:
                bad += 1
                print(f"  {a:10s} x {c:10s}: {'OVERLAP ' + str(cover) + ' px' if cover else 'closer than ' + str(gap) + ' px'}")
    print(f"{'no overlaps' if not bad else str(bad) + ' pair(s) too close'} (gap {gap} px of {res['w']})")
    return 1 if bad else 0


# ------------------------------------------------------------------ render and export
def premultiplied_resize(im, w: int):
    from PIL import Image
    h = round(im.height * w / im.width)
    return im.convert("RGBa").resize((w, h), Image.LANCZOS).convert("RGBA")


def export(name: str, master) -> dict:
    """WebP at each of the job's widths; returns the lock entry."""
    OUT.mkdir(parents=True, exist_ok=True)
    files = {}
    for w in JOBS[name]["widths"]:
        im = master if master.width == w else premultiplied_resize(master, w)
        buf = io.BytesIO()
        im.save(buf, "WEBP", **WEBP)
        rel = f"images/objects/{name}-{w}.webp"
        (ROOT / rel).write_bytes(buf.getvalue())
        files[rel] = hashlib.sha256(buf.getvalue()).hexdigest()
        print(f"  {rel}  {im.width}x{im.height}  {len(buf.getvalue()) // 1024} KB")
    return {"files": files, "aspect": [master.width, master.height]}


def render(url: str, names: list[str], quick: bool = False) -> None:
    from PIL import Image
    from playwright.sync_api import sync_playwright
    lock = json.loads(LOCK.read_text(encoding="utf-8")) if LOCK.exists() else {"images": {}}
    MASTERS.mkdir(parents=True, exist_ok=True)
    fp = fingerprint()  # each image records the inputs it was made from
    with sync_playwright() as p:
        for name in names:
            b, pg = open_page(p, url)
            job = dict(job_for(name), spp=SPP, width=JOBS[name]["master"], texRes=TEX_RES)
            if quick:
                job.update(spp=dict(O=24, A=16, B=16), width=JOBS[name]["master"] // 2)
            t0 = time.time()
            res = pg.evaluate("job => window.renderJob(job)", job)
            b.close()
            v = res["passes"]["final"]
            master = Image.frombytes("RGBA", (v["w"], v["h"]), base64.b64decode(v["b64"]))
            dest = MASTERS / f"{name}{'-quick' if quick else ''}.png"
            master.save(dest)
            print(f"{name}: {master.width}x{master.height} in {round(time.time() - t0)} s  ({dest})", flush=True)
            if quick:
                continue
            entry = export(name, master)
            entry.update(version=lock["images"].get(name, {}).get("version", 0) + 1, inputs=fp)
            lock["images"][name] = entry
            LOCK.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    if quick:
        return
    if fingerprint() != fp:  # the models or renderer were edited while this ran: these images are mixed
        for name in names:
            lock["images"][name]["inputs"] = None
        LOCK.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
        sys.exit("The models or the renderer changed during the render: render again.")
    stale = [n for n in JOBS if lock["images"].get(n, {}).get("inputs") != fp]
    print("lock updated" + (f" (still from older inputs: {', '.join(stale)})" if stale else ""))
    if not stale:
        write_markup()


def img_tag(name: str, entry: dict) -> str:
    """The slot's <img>: every width in srcset, intrinsic size of the largest, ?v= of this render."""
    slot, v = SLOTS[name], entry["version"]
    widths = JOBS[name]["widths"]
    src = lambda w: f"images/objects/{name}-{w}.webp?v={v}"
    W = widths[-1]
    H = round(W * entry["aspect"][1] / entry["aspect"][0])
    fallback = widths[len(widths) // 2]
    load = 'fetchpriority="high"' if slot.get("eager") else 'loading="lazy"'
    alt = slot.get("alt", "").replace('"', "&quot;")
    return (f'<img class="slot-img" src="{src(fallback)}" srcset="{", ".join(f"{src(w)} {w}w" for w in widths)}" '
            f'sizes="{slot_sizes(name, entry["aspect"])}" width="{W}" height="{H}" alt="{alt}" {load} decoding="async" style="--fit:{slot["fit"]}">')


def slot_sizes(name: str, aspect: list[int]) -> str:
    """<img sizes> for a slot: the width its image is drawn at, per breakpoint (see SLOT_CSS)."""
    slot, c = SLOTS[name], SLOT_CSS
    fit, a = slot["fit"], round(aspect[0] / aspect[1], 3)
    drawn = lambda w, h: f"calc({fit} * min({w}, {a} * {h}))"
    out = [] if slot["kind"] == "side" else [f"(max-width: 1024px) {drawn(c['phone_w'], c['phone_h'])}"]
    if slot["kind"] == "hero":
        return ", ".join([*out, drawn(c["hero_w"], c["hero_h"])])
    return ", ".join([*out, f"(min-width: 2560px) {round(fit * c['head_w_wide'])}px", f"{round(fit * c['head_w'])}px"])


def write_markup() -> None:
    """Each slot in index.html gets its image: <div class="pcb-slot" data-slot="NAME"><img ...></div>."""
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    html = INDEX.read_text(encoding="utf-8")
    for name in JOBS:
        if name not in lock["images"]:
            sys.exit(f"{name}: not rendered yet")
        tag = img_tag(name, lock["images"][name])
        pattern = re.compile(r'<div class="pcb-slot"[^>]*\bdata-(?:pcb-)?slot="' + re.escape(name) + r'"[^>]*>.*?</div>', re.S)
        html, n = pattern.subn(lambda m: f'<div class="pcb-slot" data-slot="{name}">{tag}</div>', html, count=1)
        if n != 1:
            sys.exit(f"slot {name} not found in index.html")
    INDEX.write_text(html, encoding="utf-8", newline="\n")
    print("index.html: slot images written")


def audit(url: str) -> int:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b, pg = open_page(p, url)
        res = pg.evaluate("window.auditModels()")
        b.close()
    seen = set()
    for r in res:
        key = (re.sub(r"@\d", "", r["name"]), r["issue"])
        if key not in seen:
            seen.add(key)
            print(f"  {r['name']}: {r['issue']}")
    print("geometry ok" if not res else f"{len(seen)} problem(s)")
    return 1 if res else 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--url", default="http://127.0.0.1:8781/tools/render-images/index.html")
    ap.add_argument("--only", help="comma-separated job names (default: all)")
    ap.add_argument("--preview", metavar="JOB")
    ap.add_argument("--parts", help="--preview: a composite's parts as JSON, instead of js/pcb/cast.js's")
    ap.add_argument("--gap", type=int, default=6, help="--preview: clear px required between parts (900 px frame)")
    ap.add_argument("--out", default="/tmp/santronica-renders", help="--preview: output folder")
    ap.add_argument("--audit", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--quick", action="store_true", help="test run: few samples, half size, nothing written to the site")
    ap.add_argument("--markup", action="store_true", help="only rewrite the slot <img> tags in index.html from the lock")
    a = ap.parse_args()
    if a.check:
        sys.exit(check())
    if a.audit:
        sys.exit(audit(a.url))
    if a.markup:
        write_markup()
        return
    if a.preview:
        sys.exit(preview(a.url, a.preview, a.parts, a.gap, Path(a.out)))
    names = a.only.split(",") if a.only else list(JOBS)
    unknown = [n for n in names if n not in JOBS]
    if unknown:
        sys.exit("unknown job(s): " + ", ".join(unknown))
    render(a.url, names, a.quick)


if __name__ == "__main__":
    main()
