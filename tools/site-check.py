#!/usr/bin/env python3
"""Browser checks for the Santronica site's 3D (headless Playwright).

  perf URL       load smoothness once the page has painted: long tasks, dropped frames, 3D timings
  scroll URL     scroll the page for 8 s while the 3D boots and count dropped frames
  smoke URL      what the daily CI smoke test checks: console errors, page errors, failed requests,
                 HTTP >= 400, while scrolling the whole page once
  stills URL     every still (hero and sections) against the live scene that takes over from it
  compare A B    every slot of build A against build B in ?pcbposter mode, seen by the window's own
                 camera (expect no difference; the hero may differ against builds whose scene.js
                 still fixed a hero camera)
  fallback URL   the main-thread fallback: ?pcbinline, and a worker that fails to start

Options: --browser chromium|firefox|webkit, --size WxH, --dsf N, --throttle N (CPU slowdown,
Chromium only), --mobile, --swiftshader (software WebGL, as CI uses).

Needs: python3 -m pip install playwright pillow && python3 -m playwright install chromium
Serve the repo first:  python3 -m http.server 8765 --bind 127.0.0.1
Example:               python3 tools/site-check.py perf http://127.0.0.1:8765/ --throttle 4
"""
import argparse
import asyncio
import io
import json
import re
import sys

from PIL import Image, ImageChops, ImageStat
from playwright.async_api import async_playwright

GPU = ["--use-angle=gl", "--enable-gpu", "--ignore-gpu-blocklist", "--disable-checker-imaging"]
SWIFTSHADER = ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist", "--disable-checker-imaging"]
WATCH = """
window.__lt = []; window.__fr = [];
new PerformanceObserver((l) => { for (const e of l.getEntries()) window.__lt.push([Math.round(e.startTime), Math.round(e.duration)]); })
  .observe({ type: 'longtask', buffered: true });
(function f(t) { window.__fr.push(t); requestAnimationFrame(f); })(0);
"""
READY = "window.SantronicaPCB && window.SantronicaPCB.ready"


async def open_page(p, a, url=None, init=True):
    browser_type = getattr(p, a.browser)
    args = (SWIFTSHADER if a.swiftshader else GPU) if a.browser == "chromium" else []
    browser = await browser_type.launch(args=args)
    w, h = (int(v) for v in a.size.split("x"))
    opts = {"viewport": {"width": w, "height": h}, "device_scale_factor": a.dsf}
    if a.mobile and a.browser != "firefox":
        opts.update(is_mobile=True, has_touch=True)
    ctx = await browser.new_context(**opts)
    page = await ctx.new_page()
    page.logs = []
    page.on("console", lambda m: page.logs.append(f"{m.type}: {m.text}"[:240]))
    page.on("pageerror", lambda e: page.logs.append(f"pageerror: {e}"[:240]))
    if init:
        await page.add_init_script(WATCH)
    if a.throttle > 1 and a.browser == "chromium":
        cdp = await ctx.new_cdp_session(page)
        await cdp.send("Emulation.setCPUThrottlingRate", {"rate": a.throttle})
    return browser, ctx, page


def errors(page):
    return [l for l in page.logs if l.startswith(("error", "pageerror"))]


async def info(page):
    return await page.evaluate("window.SantronicaPCB && window.SantronicaPCB.info()")


# ------------------------------------------------------------------ perf
async def perf(p, a):
    browser, ctx, page = await open_page(p, a)
    await page.goto(a.url, wait_until="load")
    await page.wait_for_function(READY, timeout=300000)
    await page.wait_for_timeout(3000)
    r = await page.evaluate("""() => {
      const paint = (performance.getEntriesByName('first-contentful-paint')[0] || { startTime: 0 }).startTime;
      const load = performance.getEntriesByType('navigation')[0].loadEventEnd;
      const after = Math.max(load, paint); // the page itself is painted and loaded
      const f = window.__fr.filter((t) => t > after); let dropped = 0, worst = 0;
      for (let i = 1; i < f.length; i++) { const d = f[i] - f[i - 1]; worst = Math.max(worst, d); if (d > 25) dropped++; }
      const i = window.SantronicaPCB.info();
      return { mode: window.SantronicaPCB.mode, firstPaint: Math.round(paint), load: Math.round(load),
        longTasksAfterPaint: window.__lt.filter((t) => t[0] + t[1] > after + 1), framesAfterPaint: f.length, dropped, worstFrame: Math.round(worst),
        programs: i.programs, liveAfterStart: i.timings.firstRender, timings: i.timings };
    }""")
    r["errors"] = errors(page)
    print(json.dumps(r, indent=1))
    await browser.close()
    return not r["errors"] and not r["longTasksAfterPaint"]


# ------------------------------------------------------------------ scroll
async def scroll(p, a):
    browser, ctx, page = await open_page(p, a)
    await page.goto(a.url, wait_until="load")
    await page.wait_for_timeout(300)
    t0 = await page.evaluate("performance.now()")
    await page.evaluate("""() => new Promise((done) => { const start = performance.now(), H = document.body.scrollHeight - innerHeight;
      (function s(t) { const k = (t - start) / 8000; if (k >= 1) { done(); return; }
        window.scrollTo(0, H * 0.3 * (1 - Math.cos(k * Math.PI * 2))); requestAnimationFrame(s); })(start); })""")
    r = await page.evaluate("""(t0) => { const end = performance.now() - 50; const f = window.__fr.filter((t) => t > t0 && t < end);
      let dropped = 0, worst = 0; for (let i = 1; i < f.length; i++) { const d = f[i] - f[i - 1]; worst = Math.max(worst, d); if (d > 25) dropped++; }
      return { frames: f.length, dropped, worstFrame: Math.round(worst), longTasks: window.__lt.filter((t) => t[0] > t0) }; }""", t0)
    r["errors"] = errors(page)
    print(json.dumps(r))
    await browser.close()
    return not r["errors"] and not r["longTasks"]


# ------------------------------------------------------------------ smoke
async def smoke(p, a):
    browser, ctx, page = await open_page(p, a, init=False)
    problems = []
    page.on("console", lambda m: m.type == "error" and problems.append(f"console error: {m.text}"))
    page.on("pageerror", lambda e: problems.append(f"page error: {e}"))
    page.on("requestfailed", lambda r: problems.append(f"failed request: {r.url} {r.failure}"))
    page.on("response", lambda r: r.status >= 400 and problems.append(f"HTTP {r.status}: {r.url}"))
    resp = await page.goto(a.url, wait_until="networkidle", timeout=60000)
    if not resp or resp.status != 200:
        problems.append(f"document HTTP {resp.status if resp else 'none'}")
    await page.evaluate("""async () => { for (let y = 0; y < document.body.scrollHeight; y += 400) { window.scrollTo(0, y); await new Promise((r) => setTimeout(r, 150)); } }""")
    await page.wait_for_timeout(1500)
    try:
        await page.wait_for_function(READY, timeout=300000)
    except Exception:
        problems.append("3D never went live")
    print(json.dumps({"mode": await page.evaluate("window.SantronicaPCB && SantronicaPCB.mode"), "problems": problems}))
    await browser.close()
    return not problems


# ------------------------------------------------------------------ stills
async def slot_list(page):
    return await page.evaluate("""() => [...document.querySelectorAll('[data-pcb-slot]')].map((el) => { const r = el.getBoundingClientRect();
      return { name: el.dataset.pcbSlot, cy: r.top + scrollY + r.height / 2, w: r.width, still: !!el.querySelector('.pcb-poster') }; })
      .filter((s) => s.w > 2)""")


def diff(a, b):
    d = ImageChops.difference(a.convert("RGB"), b.convert("RGB"))
    g = d.convert("L")
    big = sum(1 for v in g.getdata() if v > 60)
    return sum(ImageStat.Stat(d).mean) / 3, 100 * big / (a.size[0] * a.size[1])


def aligned_diff(a, b, reach):
    """diff() at the best alignment of b against a within `reach` device px each way. A still is an
    <img>, which the browser puts on whole device pixels; the live scene draws at the exact
    fractional position. So up to a pixel apart is expected, and is what to look past."""
    a, b = a.convert("RGB"), b.convert("RGB")
    w, h = a.size
    def crops(dx, dy):
        return (a.crop((max(0, dx), max(0, dy), w + min(0, dx), h + min(0, dy))),
                b.crop((max(0, -dx), max(0, -dy), w + min(0, -dx), h + min(0, -dy))))
    def mean(dx, dy):
        return sum(ImageStat.Stat(ImageChops.difference(*crops(dx, dy))).mean)
    shifts = [(dx, dy) for dy in range(-reach, reach + 1) for dx in range(-reach, reach + 1)]
    dx, dy = min(shifts, key=lambda s: mean(*s))
    return (*diff(*crops(dx, dy)), (dx, dy))


async def still_vs_live(p, a, slot):
    """Load with the object resting in `slot`; compare its still (before the 3D is live) with the
    live scene's first frames (frozen at the take-over, still hidden)."""
    browser, ctx, page = await open_page(p, a, init=False)
    await page.goto(a.url, wait_until="domcontentloaded")
    h = int(a.size.split("x")[1])
    slots = {s["name"]: s for s in await slot_list(page)}
    y = 0 if slot == "hero" else max(0, slots[slot]["cy"] - h / 2)
    await page.evaluate(f"window.scrollTo(0, {y})")
    await page.wait_for_load_state("load")
    await page.wait_for_timeout(1800)
    sel = f'[data-pcb-slot="{slot}"] .pcb-poster'
    box = await page.evaluate("""(sel) => { const r = document.querySelector(sel).getBoundingClientRect();
      return [Math.max(0, r.left), Math.max(0, r.top), Math.min(innerWidth, r.right), Math.min(innerHeight, r.bottom)]; }""", sel)
    clip = {"x": box[0], "y": box[1], "width": box[2] - box[0], "height": box[3] - box[1]}
    if clip["width"] < 20 or clip["height"] < 20:
        await browser.close()
        return None
    still = Image.open(io.BytesIO(await page.screenshot(clip=clip)))
    await page.wait_for_function(READY, timeout=300000, polling=10)
    await page.evaluate("SantronicaPCB.freeze(true)")
    await page.add_style_tag(content=".pcb-poster{display:none!important}.pcb-stage{opacity:1!important;transition:none!important}")
    await page.wait_for_timeout(250)
    live = Image.open(io.BytesIO(await page.screenshot(clip=clip)))
    i = await info(page)
    mean, pct, shift = aligned_diff(still, live, round(a.dsf))
    if a.save:
        w, hh = still.size
        o = Image.new("RGB", (w * 3 + 20, hh), "red")
        o.paste(still.convert("RGB"), (0, 0)); o.paste(live.convert("RGB"), (w + 10, 0))
        o.paste(ImageChops.difference(still.convert("RGB"), live.convert("RGB")).point(lambda v: min(255, v * 4)), (2 * w + 20, 0))
        o.save(f"{a.save}/still-{slot}-{a.size}.png")
    errs = errors(page)
    await browser.close()
    return {"slot": slot, "mean": round(mean, 2), "pixels>60 %": round(pct, 2), "shift px": shift,
            "pair": i and i.get("activePair"), "errors": errs}


async def stills(p, a):
    browser, ctx, page = await open_page(p, a, init=False)
    await page.goto(a.url, wait_until="domcontentloaded")
    names = [s["name"] for s in await slot_list(page) if s["still"]]
    await browser.close()
    ok = True
    for name in names:
        r = await still_vs_live(p, a, name)
        if r is None:
            print(json.dumps({"slot": name, "skipped": "not on screen at this size"}))
            continue
        good = r["mean"] < a.tolerance and not r["errors"]
        ok = ok and good
        print(json.dumps({**r, "ok": good}))
    return ok


# ------------------------------------------------------------------ compare
# Takes the stills' cameras off the page before the 3D reads the slots, so every slot is seen by the
# window's own camera (builds before per-slot stills had a camera only for the hero, in scene.js).
NO_STILL_CAMERAS = """document.addEventListener('DOMContentLoaded', () => {
  for (const el of document.querySelectorAll('[data-pcb-camera]')) el.removeAttribute('data-pcb-camera'); });"""


async def shots(p, a, base):
    browser, ctx, page = await open_page(p, a, init=False)
    await page.add_init_script(NO_STILL_CAMERAS)
    await page.goto(base + ("&" if "?" in base else "?") + "pcbposter", wait_until="load")
    await page.wait_for_function(READY, timeout=300000)
    await page.wait_for_timeout(1500)
    h = int(a.size.split("x")[1])
    out = {}
    for s in await slot_list(page):
        await page.evaluate(f"window.scrollTo(0, {max(0, s['cy'] - h / 2)})")
        await page.wait_for_timeout(1600)
        await page.evaluate("Promise.resolve(window.SantronicaPCB.snap()).then(() => window.SantronicaPCB.freeze(true))")
        await page.wait_for_timeout(400)
        await page.add_style_tag(content=".pcb-poster{display:none!important}")
        out[s["name"]] = Image.open(io.BytesIO(await page.screenshot()))
        await page.evaluate("window.SantronicaPCB.freeze(false)")
    errs = errors(page)
    await browser.close()
    return out, errs


async def compare(p, a):
    A, ea = await shots(p, a, a.url)
    B, eb = await shots(p, a, a.other)
    ok = not ea and not eb
    print(json.dumps({"errorsA": ea, "errorsB": eb}))
    for name in A:
        if name not in B:
            continue
        mean, pct = diff(A[name], B[name])
        d = ImageChops.difference(A[name].convert("RGB"), B[name].convert("RGB")).convert("L").point(lambda v: 255 if v > 24 else 0)
        n = sum(1 for v in d.getdata() if v)
        same = n == 0
        if name != "hero":
            ok = ok and same
        print(json.dumps({"slot": name, "mean": round(mean, 3), "pixels>24": n, "identical": same}))
    return ok


# ------------------------------------------------------------------ fallback
async def fallback(p, a):
    ok = True
    for label, url, broken in (("?pcbinline", a.url + ("&" if "?" in a.url else "?") + "pcbinline", False), ("worker fails to start", a.url, True)):
        browser, ctx, page = await open_page(p, a, init=False)
        if broken:
            await ctx.route(re.compile(r".*/js/pcb/worker\.js.*"), lambda r: r.fulfill(status=200, content_type="application/javascript",
                body="self.onmessage = () => self.postMessage({ t: 'fail', msg: 'simulated failure' });"))
        await page.goto(url, wait_until="load")
        try:
            await page.wait_for_function(READY, timeout=300000)
            live = True
        except Exception:
            live = False
        mode = await page.evaluate("window.SantronicaPCB && SantronicaPCB.mode")
        errs = errors(page)
        good = live and mode == "inline" and not errs
        ok = ok and good
        print(json.dumps({"case": label, "live": live, "mode": mode, "errors": errs, "ok": good}))
        await browser.close()
    return ok


async def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["perf", "scroll", "smoke", "stills", "compare", "fallback"])
    ap.add_argument("url")
    ap.add_argument("other", nargs="?", help="second build, for compare")
    ap.add_argument("--browser", default="chromium", choices=["chromium", "firefox", "webkit"])
    ap.add_argument("--size", default="1366x632")
    ap.add_argument("--dsf", type=float, default=1)
    ap.add_argument("--throttle", type=float, default=1)
    ap.add_argument("--mobile", action="store_true")
    ap.add_argument("--swiftshader", action="store_true")
    ap.add_argument("--tolerance", type=float, default=6.0, help="stills: largest mean pixel difference allowed, at the best alignment within 1 CSS px")
    ap.add_argument("--save", help="stills: folder for side-by-side images")
    a = ap.parse_args()
    async with async_playwright() as p:
        ok = await globals()[a.command](p, a)
    print("PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main())
