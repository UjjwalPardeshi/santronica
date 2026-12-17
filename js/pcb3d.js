/*
 * Santronica — floating 3D objects (the PCB, a phone, a laptop, an FPGA, a field device): the page side.
 *
 * Loaded only when the <head> probe found WebGL, no reduced motion, no Save-Data and a capable
 * device (html.pcb). It waits until the page has loaded and gone idle, so the hero's text and its
 * still image paint first, then starts the 3D engine (js/pcb/engine.js):
 *   - in a Web Worker on an OffscreenCanvas wherever the browser can: building, compiling and
 *     drawing never run on the page's main thread, so scrolling and input stay smooth however
 *     long the GPU takes;
 *   - otherwise on the main thread, in short tasks.
 * This side only measures the [data-pcb-slot] boxes (slots.js) and forwards scroll, pointer, resize
 * and visibility; the engine answers with the canvas opacity, and "live" after its first frame.
 * The hero still (.pcb-poster) covers the canvas until then and steps aside once it is live.
 *
 * Contract: window.SantronicaPCB { ready, mode, snap() → Promise<info>, freeze(on), isSettled(),
 * info() (last known) }, html.pcb-live after the first frame, html.pcb-failed on any failure.
 * ?pcbdebug HUD, ?pcbposter (no float or tilt: for rendering the still), ?pcbinline (no worker).
 */
import { readSlots, slotModels } from './pcb/slots.js?v=4';

const html = document.documentElement;
const params = new URLSearchParams(location.search);
const DEBUG = params.has('pcbdebug');
const POSTER = params.has('pcbposter');
const coarse = matchMedia('(pointer: coarse)').matches;
const finePointer = matchMedia('(hover: hover) and (pointer: fine)').matches;

let settled = false, lastInfo = null, nextId = 1, frozen = false;
const replies = new Map(); // snap requests not answered yet, by id
let send = () => {}; // set by connect() once an engine starts
/** Talk to a (new) engine: replay what it must know that was asked before it existed. */
function connect(fn) {
  send = fn;
  if (frozen) send({ t: 'freeze', on: true });
  for (const id of replies.keys()) send({ t: 'snap', id });
}

const api = (window.SantronicaPCB = {
  ready: false,
  mode: null,
  /** Lay out, jump every spring to rest and draw once (for screenshots). Resolves with info(). */
  snap: () => new Promise((resolve) => { const id = nextId++; replies.set(id, resolve); send({ t: 'snap', id }); }),
  /** Test hook: stop per-frame drawing (snap() still draws) for deterministic screenshots. */
  freeze: (on = true) => { frozen = !!on; send({ t: 'freeze', on: frozen }); },
  isSettled: () => settled,
  info: () => lastInfo,
});

// Once the live scene shows, the section stages' stills are never seen again (the hero's stays: it
// is the hero image if the 3D fails later, when the section stages collapse). Hide them once they
// have faded (.pcb-live .pcb-poster in css/sections.css: gone after 1.2 s), so lazy ones further
// down aren't downloaded as the visitor scrolls. Their cameras stay readable (slots.js).
const STILLS_GONE_MS = 1300;
function retireStills() {
  setTimeout(() => {
    for (const img of document.querySelectorAll('.pcb-slot-wrapper .pcb-poster')) img.hidden = true;
  }, STILLS_GONE_MS);
}

function fail(msg) {
  if (!html.classList.contains('pcb-failed')) console.warn('[pcb] disabled:', msg);
  html.classList.remove('pcb-live');
  html.classList.add('pcb-failed');
}

const stage = document.getElementById('pcbStage') || document.body.appendChild(Object.assign(document.createElement('div'), { id: 'pcbStage', className: 'pcb-stage' }));
stage.setAttribute('aria-hidden', 'true');
let canvas = null;
/** A new canvas each time: once handed to a worker, a canvas can't be drawn on here any more. */
function freshCanvas() {
  if (canvas) canvas.remove();
  canvas = document.createElement('canvas');
  canvas.setAttribute('role', 'presentation');
  canvas.style.cssText = 'display:block;width:100%;height:100%;opacity:0;';
  stage.appendChild(canvas);
  return canvas;
}

let hud = null;
if (DEBUG) {
  html.classList.add('pcb-debug');
  hud = document.createElement('div');
  hud.id = 'pcbHud';
  hud.style.cssText = 'position:fixed;left:12px;bottom:12px;z-index:9999;font:12px/1.4 ui-monospace,monospace;background:rgba(0,0,0,.72);color:#9ef;padding:8px 10px;border-radius:8px;pointer-events:none;white-space:pre';
  document.body.appendChild(hud);
}

const view = () => ({ vw: stage.clientWidth || innerWidth, vh: stage.clientHeight || innerHeight, scrollX, scrollY, slots: readSlots() });
const envFor = (worker) => ({
  ...view(), dpr: devicePixelRatio || 1, coarse, finePointer, debug: DEBUG, poster: POSTER,
  palette: stage.dataset.pcbPalette || 'green', models: slotModels(), worker, visible: !document.hidden,
});

function onMessage(m) {
  switch (m && m.t) {
    case 'opacity': canvas.style.opacity = String(m.v); break;
    case 'live': html.classList.add('pcb-live'); api.ready = true; send({ t: 'shown' }); retireStills(); break;
    case 'settled': settled = !!m.v; break;
    case 'state': lastInfo = m.info; break;
    case 'reply': {
      lastInfo = m.info;
      const resolve = replies.get(m.id);
      replies.delete(m.id);
      if (resolve) resolve(m.info);
      break;
    }
    case 'hud': if (hud) hud.textContent = m.text; break;
    case 'fail': fail(m.msg); break;
    default: break;
  }
}

async function startInline() {
  api.mode = 'inline';
  const cv = freshCanvas();
  // The textures draw text in Geist: wait for the page's fonts (briefly).
  if (document.fonts && document.fonts.ready) await Promise.race([document.fonts.ready, new Promise((r) => setTimeout(r, 1500))]);
  const { createEngine } = await import('./pcb/engine.js?v=4');
  const engine = createEngine({ canvas: cv, env: envFor(false), post: onMessage });
  connect((m) => engine.handle(m));
}

function startWorker() {
  let worker;
  try { worker = new Worker(new URL('./pcb/worker.js?v=4', import.meta.url), { type: 'module' }); }
  catch (err) { return false; }
  api.mode = 'worker';
  let fellBack = false;
  // Anything that stops the worker before its first frame (no WebGL or no 2D canvas in workers,
  // the worker failing to load): draw on the main thread instead, with the same engine.
  const fallBack = (why) => {
    if (fellBack || api.ready) return false;
    fellBack = true;
    worker.terminate();
    send = () => {};
    console.info('[pcb] drawing on the main thread:', why);
    startInline().catch((err) => fail(err && err.message ? err.message : err));
    return true;
  };
  worker.onmessage = (e) => {
    if (fellBack) return;
    const m = e.data;
    if (m && m.t === 'fail' && fallBack(m.msg)) return;
    onMessage(m);
  };
  worker.onerror = (e) => {
    if (e && e.preventDefault) e.preventDefault();
    if (!fallBack((e && e.message) || 'worker failed to start')) fail((e && e.message) || 'worker error');
  };
  const offscreen = freshCanvas().transferControlToOffscreen();
  worker.postMessage({ t: 'init', canvas: offscreen, env: envFor(true) }, [offscreen]);
  connect((m) => worker.postMessage(m));
  return true;
}

function wire() {
  let layoutTimer = 0;
  const relayout = () => { clearTimeout(layoutTimer); layoutTimer = setTimeout(() => send({ t: 'layout', ...view() }), 120); };
  addEventListener('resize', relayout, { passive: true });
  if ('ResizeObserver' in window) new ResizeObserver(relayout).observe(document.body);
  addEventListener('scroll', () => send({ t: 'scroll', x: scrollX, y: scrollY }), { passive: true });
  if (finePointer && !POSTER) {
    // One pointer message per frame at most.
    let px = 0.5, py = 0.5, queued = false;
    addEventListener('pointermove', (e) => {
      px = e.clientX / innerWidth; py = e.clientY / innerHeight;
      if (queued) return;
      queued = true;
      requestAnimationFrame(() => { queued = false; send({ t: 'pointer', x: px, y: py }); });
    }, { passive: true });
  }
  document.addEventListener('visibilitychange', () => send({ t: 'visible', on: !document.hidden }));
}

function start() {
  const workerOk = !params.has('pcbinline') && typeof Worker === 'function' && typeof OffscreenCanvas === 'function' &&
    'transferControlToOffscreen' in HTMLCanvasElement.prototype;
  if (!(workerOk && startWorker())) startInline().catch((err) => fail(err && err.message ? err.message : err));
  wire();
}

// Start once the page has loaded and the browser is idle: the hero paints first, at full speed.
const whenIdle = (fn) => ('requestIdleCallback' in window ? requestIdleCallback(fn, { timeout: 1200 }) : setTimeout(fn, 200));
if (POSTER) start();
else if (document.readyState === 'complete') whenIdle(start);
else addEventListener('load', () => whenIdle(start), { once: true });
