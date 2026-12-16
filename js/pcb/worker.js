/*
 * Web Worker entry for the 3D engine (see pcb3d.js). The page hands over an OffscreenCanvas, then
 * streams layout, scroll and pointer messages; every heavy step (painting textures, building the
 * models, compiling shaders, drawing) happens here, off the page's main thread.
 * The screens and labels on the models are drawn in Geist, so the fonts are loaded into the worker
 * first (the page's @font-face rules don't reach it); the engine module loads meanwhile.
 */
const FONTS = [
  ['Geist', '../../fonts/geist-variable.woff2'],
  ['Geist Mono', '../../fonts/geist-mono-variable.woff2'],
];

async function loadFonts() {
  if (!self.fonts || typeof FontFace !== 'function') return; // the textures fall back to system fonts
  const loads = FONTS.map(([family, path]) =>
    new FontFace(family, `url("${new URL(path, import.meta.url).href}")`, { weight: '100 900', style: 'normal' })
      .load()
      .then((face) => self.fonts.add(face)));
  await Promise.race([Promise.allSettled(loads), new Promise((r) => setTimeout(r, 3000))]);
}

const enginePromise = import('./engine.js?v=3');
const fontsPromise = loadFonts();

let engine = null;
const early = [];

self.onmessage = async (e) => {
  const msg = e.data;
  if (!msg || msg.t !== 'init') {
    if (engine) engine.handle(msg); else early.push(msg);
    return;
  }
  try {
    const [{ createEngine }] = await Promise.all([enginePromise, fontsPromise]);
    engine = createEngine({ canvas: msg.canvas, env: msg.env, post: (m) => self.postMessage(m) });
    for (const m of early.splice(0)) engine.handle(m);
  } catch (err) {
    self.postMessage({ t: 'fail', msg: `3D engine failed to load: ${err && err.message ? err.message : err}` });
  }
};
