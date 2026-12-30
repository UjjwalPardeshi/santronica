#!/usr/bin/env python3
"""Browser checks for the Santronica site (headless Playwright).

  perf URL     load: largest contentful paint (and which element), layout shift, long tasks after the
               first paint, bytes downloaded (all, and the object images)
  smoke URL    what the daily CI smoke test checks: console errors, page errors, failed requests,
               HTTP >= 400, while scrolling the whole page once
  images URL   every object slot (all of render.py's SLOTS, the hero showing at every size): the image
               shows (loaded, not broken), the browser picked a srcset width sharp enough for its size
               on this screen, slots hidden at this size download nothing, and the page is never wider
               than the window
  shots URL    a screenshot of every slot on screen at this size (--save DIR), for looking at

Options: --browser chromium|firefox|webkit, --size WxH, --dsf N, --throttle N (CPU slowdown,
Chromium only), --mobile, --save DIR.

Needs: python3 -m pip install playwright && python3 -m playwright install chromium firefox webkit
Serve the repo first:  python3 -m http.server 8765 --bind 127.0.0.1
Example:               python3 tools/site-check.py images http://127.0.0.1:8765/ --size 390x844 --dsf 3 --mobile
"""
import argparse
import asyncio
import importlib.util
import json
import sys
from pathlib import Path

from playwright.async_api import async_playwright

LCP_BUDGET_MS = 2500  # "good" largest contentful paint


def slot_names():
    """The object slots the page must have: the renderer's SLOTS (tools/render-images/render.py)."""
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("render", Path(__file__).resolve().parent / "render-images" / "render.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return list(mod.SLOTS)


async def open_page(p, a, observe=False):
    browser = await getattr(p, a.browser).launch()
    w, h = (int(v) for v in a.size.split("x"))
    opts = {"viewport": {"width": w, "height": h}, "device_scale_factor": a.dsf}
    if a.mobile and a.browser != "firefox":
        opts.update(is_mobile=True, has_touch=True)
    ctx = await browser.new_context(**opts)
    page = await ctx.new_page()
    page.logs = []
    page.on("console", lambda m: m.type == "error" and page.logs.append(f"console error: {m.text}"[:240]))
    page.on("pageerror", lambda e: page.logs.append(f"page error: {e}"[:240]))
    if a.throttle > 1 and a.browser == "chromium":
        cdp = await ctx.new_cdp_session(page)
        await cdp.send("Emulation.setCPUThrottlingRate", {"rate": a.throttle})
    if observe:
        await page.add_init_script("""
          window.__lcp = []; window.__cls = 0; window.__lt = [];
          const watch = (type, fn) => { try { new PerformanceObserver((l) => l.getEntries().forEach(fn)).observe({ type, buffered: true }); } catch (e) {} };
          watch('largest-contentful-paint', (e) => window.__lcp.push({ t: e.startTime, el: e.element ? e.element.tagName + '.' + (e.element.className || '') : '', url: e.url || '' }));
          watch('layout-shift', (e) => { if (!e.hadRecentInput) window.__cls += e.value; });
          watch('longtask', (e) => window.__lt.push([Math.round(e.startTime), Math.round(e.duration)]));
        """)
    return browser, page


async def scroll_through(page):
    await page.evaluate("""async () => { for (let y = 0; y < document.body.scrollHeight; y += 400) {
      window.scrollTo(0, y); await new Promise((r) => setTimeout(r, 150)); } window.scrollTo(0, 0); }""")


# ------------------------------------------------------------------ perf
async def perf(p, a):
    browser, page = await open_page(p, a, observe=True)
    await page.goto(a.url, wait_until="load")
    await page.wait_for_timeout(2500)
    r = await page.evaluate("""() => {
      const paint = (performance.getEntriesByName('first-contentful-paint')[0] || { startTime: 0 }).startTime;
      const res = performance.getEntriesByType('resource'), nav = performance.getEntriesByType('navigation')[0];
      const kb = (list) => Math.round(list.reduce((s, e) => s + (e.transferSize || e.encodedBodySize || 0), 0) / 1024);
      const objects = res.filter((e) => e.name.includes('/images/objects/'));
      const lcp = window.__lcp[window.__lcp.length - 1] || {};
      return { firstPaint: Math.round(paint), lcp: Math.round(lcp.t || 0), lcpElement: lcp.el || '', lcpUrl: (lcp.url || '').split('/').pop(),
        cls: +window.__cls.toFixed(4), longTasksAfterPaint: window.__lt.filter((t) => t[0] + t[1] > paint + 1),
        kbTotal: kb(res) + Math.round((nav.transferSize || nav.encodedBodySize || 0) / 1024), kbObjectImages: kb(objects),
        objectImages: objects.map((e) => e.name.split('/').pop().split('?')[0]),
        scripts: res.filter((e) => /\\.m?js(\\?|$)/.test(e.name)).map((e) => e.name.split('/').pop()) };
    }""")
    r["errors"] = page.logs
    # Chromium only: other engines report no long tasks / layout shifts / LCP the same way.
    budget = LCP_BUDGET_MS * max(1.0, a.throttle / 2)
    ok = not r["errors"] and r["cls"] < 0.02 and not r["longTasksAfterPaint"] and (a.browser != "chromium" or 0 < r["lcp"] < budget)
    print(json.dumps(r, indent=1))
    await browser.close()
    return ok


# ------------------------------------------------------------------ smoke
async def smoke(p, a):
    browser, page = await open_page(p, a)
    problems = []
    page.on("requestfailed", lambda r: problems.append(f"failed request: {r.url} {r.failure}"))
    page.on("response", lambda r: r.status >= 400 and problems.append(f"HTTP {r.status}: {r.url}"))
    resp = await page.goto(a.url, wait_until="networkidle", timeout=60000)
    if not resp or resp.status != 200:
        problems.append(f"document HTTP {resp.status if resp else 'none'}")
    await scroll_through(page)
    await page.wait_for_timeout(1000)
    problems += page.logs
    print(json.dumps({"problems": problems}))
    await browser.close()
    return not problems


# ------------------------------------------------------------------ images
async def images(p, a):
    browser, page = await open_page(p, a)
    await page.goto(a.url, wait_until="load")
    await scroll_through(page)
    await page.wait_for_timeout(800)
    r = await page.evaluate("""(dsf) => {
      const out = [], requested = performance.getEntriesByType('resource').map((e) => e.name);
      for (const slot of document.querySelectorAll('[data-slot]')) {
        const img = slot.querySelector('img'), box = slot.getBoundingClientRect(), name = slot.dataset.slot;
        const got = requested.filter((u) => u.includes('/images/objects/' + name + '-')).map((u) => u.split('/').pop());
        if (box.width < 2 || box.height < 2) { out.push({ slot: name, visible: false, downloaded: got }); continue; }
        const ib = img.getBoundingClientRect();
        // object-fit: contain draws the picture at the largest scale that fits the element's box
        const k = Math.min(ib.width / img.naturalWidth, ib.height / img.naturalHeight) || 0;
        const drawnW = img.naturalWidth * k;
        const widths = [...img.srcset.matchAll(/ (\\d+)w/g)].map((m) => +m[1]);
        const picked = parseInt((img.currentSrc.match(/-(\\d+)\\.webp/) || [])[1] || '0', 10);
        out.push({ slot: name, visible: true, loaded: img.complete && img.naturalWidth > 0, picked, drawnCssW: Math.round(drawnW),
          needPx: Math.round(drawnW * dsf), sharp: picked >= Math.min(drawnW * dsf * 0.85, Math.max(...widths)),
          hasSize: img.hasAttribute('width') && img.hasAttribute('height'), lazy: img.loading, priority: img.getAttribute('fetchpriority') || '' });
      }
      return { slots: out, pageWider: document.documentElement.scrollWidth > document.documentElement.clientWidth };
    }""", a.dsf)
    problems = list(page.logs)
    if r["pageWider"]:
        problems.append("the page is wider than the window")
    found = [s["slot"] for s in r["slots"]]
    if sorted(found) != sorted(slot_names()):
        problems.append(f"slots on the page {found}, expected {slot_names()}")
    if not any(s["slot"] == "hero" and s["visible"] for s in r["slots"]):
        problems.append("hero: no image showing")
    for s in r["slots"]:
        if not s["visible"]:
            if s["downloaded"]:
                problems.append(f"{s['slot']}: hidden at this size, but downloaded {s['downloaded']}")
            continue
        if not s["loaded"]:
            problems.append(f"{s['slot']}: image not loaded")
        if not s["sharp"]:
            problems.append(f"{s['slot']}: picked {s['picked']} px for {s['needPx']} device px")
        if not s["hasSize"]:
            problems.append(f"{s['slot']}: no width/height (layout shift)")
        if s["slot"] == "hero" and (s["lazy"] == "lazy" or s["priority"] != "high"):
            problems.append("hero: must load eagerly with fetchpriority=high")
    for s in r["slots"]:
        print(json.dumps(s))
    print(json.dumps({"problems": problems}))
    await browser.close()
    return not problems


# ------------------------------------------------------------------ shots
async def shots(p, a):
    if not a.save:
        sys.exit("shots needs --save DIR")
    browser, page = await open_page(p, a)
    await page.goto(a.url, wait_until="load")
    await scroll_through(page)
    names = await page.evaluate("[...document.querySelectorAll('[data-slot]')].filter((s) => s.getBoundingClientRect().width > 2).map((s) => s.dataset.slot)")
    for name in names:
        # the slot's row: its wrapper's parent (the heading row, or the hero)
        row = page.locator(f'[data-slot="{name}"]').locator("xpath=../..")
        await row.scroll_into_view_if_needed()
        await page.wait_for_timeout(400)
        path = f"{a.save}/{name}-{a.size}.png"
        await row.screenshot(path=path)
        print(path)
    await browser.close()
    return True


async def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["perf", "smoke", "images", "shots"])
    ap.add_argument("url")
    ap.add_argument("--browser", default="chromium", choices=["chromium", "firefox", "webkit"])
    ap.add_argument("--size", default="1366x632")
    ap.add_argument("--dsf", type=float, default=1)
    ap.add_argument("--throttle", type=float, default=1)
    ap.add_argument("--mobile", action="store_true")
    ap.add_argument("--save")
    a = ap.parse_args()
    async with async_playwright() as p:
        ok = await {"perf": perf, "smoke": smoke, "images": images, "shots": shots}[a.cmd](p, a)
    print("PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main())
