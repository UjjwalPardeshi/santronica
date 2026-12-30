/*
 * Offline renderer for the site's object images (tools/render-images/render.py drives it).
 * The models are the procedural ones in js/pcb; they are path traced (three-gpu-pathtracer) with a
 * studio environment and a shadow on an invisible floor, into RGBA images with a clear background.
 *   window.renderJob(job)  -> { passes: {name: {w,h,b64}}, stats }  path traced (RGBA8, straight alpha, sRGB)
 *   window.previewJob(job) -> { preview, masks: {part: b64}, w, h }   quick raster view + one silhouette per part
 *   window.auditModels()   -> geometry problems (audit.js)
 */
import * as THREE from 'three';
import { WebGLPathTracer } from 'three-gpu-pathtracer';
import { poseQuaternion } from '/js/pcb/pose.js';
import { PcbModel } from '/js/pcb/board.js';
import { boardTextureJobs } from '/js/pcb/textures.js';
import { Ensemble } from '/js/pcb/ensemble.js';
import { COMPOSITES } from '/js/pcb/cast.js';
import { makeStudioEnv } from './studio.js';
import { flatten } from './flatten.js';
import { composite, encode, bilateral } from './compose.js';
import { auditGroup } from './audit.js';

const log = (...a) => { console.log(...a); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const KEY_DIR = new THREE.Vector3(-0.55, 0.95, 0.75).normalize();

async function loadFonts() {
  const loads = [];
  for (const fam of ['Geist', 'Geist Mono']) for (const w of [100, 200, 300, 400, 500, 600, 700, 800, 900]) loads.push(document.fonts.load(`${w} 20px "${fam}"`));
  await Promise.all(loads);
  await document.fonts.ready;
}

/** The parts of a job's composite: the job's own list if it has one, else cast.js's. */
const partsOf = (job) => job.parts || COMPOSITES[job.composite];

async function buildModels(names, texRes, { phoneLean = null } = {}) {
  const models = {};
  for (const name of names) {
    if (name === 'pcb') {
      const { result, jobs } = boardTextureJobs({ res: texRes, palette: 'green', anisotropy: 8 });
      for (const j of jobs) { j(); await sleep(0); }
      models.pcb = new PcbModel({ texRes, palette: 'green', anisotropy: 8, textures: result });
    } else {
      const mod = await import(`/js/pcb/models/${name}.js`);
      const Cls = { chip: mod.ChipModel, device: mod.DeviceModel, laptop: mod.LaptopModel, phone: mod.PhoneModel }[name];
      models[name] = new Cls({ texRes, anisotropy: 8, ...(name === 'phone' && phoneLean ? { stand: phoneLean } : {}) });
    }
  }
  return models;
}

/** Lowest point of the subject's visible geometry, in the root's (posed model's) frame. */
function lowestY(root, subject) {
  root.updateMatrixWorld(true);
  const inv = root.matrixWorld.clone().invert(), m = new THREE.Matrix4(), mi = new THREE.Matrix4(), v = new THREE.Vector3();
  const shown = (o) => { for (let a = o; a; a = a.parent) if (!a.visible) return false; return true; };
  let lo = Infinity;
  subject.traverse((o) => {
    if (!o.isMesh || !shown(o)) return;
    const pos = o.geometry.attributes.position;
    m.multiplyMatrices(inv, o.matrixWorld);
    const n = o.isInstancedMesh ? o.count : 1;
    for (let k = 0; k < n; k++) {
      if (o.isInstancedMesh) { o.getMatrixAt(k, mi); mi.premultiply(m); } else mi.copy(m);
      for (let i = 0; i < pos.count; i++) lo = Math.min(lo, v.fromBufferAttribute(pos, i).applyMatrix4(mi).y);
    }
  });
  return lo;
}

/**
 * Posed object + invisible floor under it. A composite's parts already stand on y = 0 (their anchors);
 * a single model is centred on its box, so its floor goes to its lowest point.
 */
async function buildSubject(job, texRes) {
  const parts = job.composite ? partsOf(job) : null;
  const names = parts ? [...new Set(parts.map((p) => p.model))] : [job.model];
  const phone = parts && parts.find((p) => p.model === 'phone' && p.stand);
  const models = await buildModels(names, texRes, { phoneLean: phone ? { tilt: phone.rotation[0], yaw: phone.rotation[1] } : null });
  // Screens are lit only by their own glow: job.screens scales it (laptop, phone, the device's LCD).
  if (job.screens) for (const m of Object.values(models)) m.group.traverse((o) => {
    if (o.isMesh) for (const mat of [].concat(o.material)) if (mat.emissiveMap) mat.emissiveIntensity *= job.screens;
  });
  const root = new THREE.Group();
  const subject = new THREE.Group();
  root.add(subject);
  root.quaternion.copy(poseQuaternion(job.pose));
  let hull;
  if (job.composite) {
    const ens = new Ensemble(models, { [job.composite]: parts });
    ens.show(job.composite);
    subject.add(ens.holder);
    hull = ens.hull(job.composite, 0);
    subject.userData.parts = parts.map((p, i) => ({ name: `${i}:${p.model}`, group: models[p.model].group }));
  } else {
    const m = models[job.model];
    m.setExplode(job.explode || 0);
    subject.add(m.group);
    hull = m.hull(job.explode || 0);
  }
  root.updateMatrixWorld(true);
  if (!job.noFlatten) flatten(subject);
  let r = 0;
  for (let i = 0; i < hull.length; i += 3) r = Math.max(r, Math.hypot(hull[i], hull[i + 1], hull[i + 2]));
  const floorGeo = new THREE.CircleGeometry(r * 14, 128); floorGeo.rotateX(-Math.PI / 2);
  const floorMat = new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 1, metalness: 0 });
  const floor = new THREE.Mesh(floorGeo, floorMat);
  const floorY = job.composite ? 0 : lowestY(root, subject);
  floor.position.y = floorY - 0.01 * Math.max(1, r / 100);
  root.add(floor);
  return { root, subject, floor, floorY, hull, radius: r };
}

/** World-space points to frame: the hull plus its shadow footprint on the floor. */
function framingPoints(root, hull, floorY = 0) {
  const q = root.quaternion, n = new THREE.Vector3(0, 1, 0).applyQuaternion(q);
  const L = KEY_DIR.clone();
  const pts = [], p = new THREE.Vector3();
  const nl = n.dot(L);
  for (let i = 0; i < hull.length; i += 3) {
    p.set(hull[i], hull[i + 1], hull[i + 2]).applyQuaternion(q);
    pts.push(p.clone());
    const h = n.dot(p) - floorY; // height above the floor plane
    if (nl > 0.1) pts.push(p.clone().addScaledVector(L, -h / nl));
    // soft-light spread of the shadow
    const flo = p.clone().addScaledVector(n, -h);
    pts.push(flo);
  }
  return pts;
}

function frameCamera(pts, fov, margin = 1.1) {
  const box = new THREE.Box3().setFromPoints(pts);
  const c = box.getCenter(new THREE.Vector3());
  const t = Math.tan((fov * Math.PI) / 360);
  let zc = -Infinity;
  for (const p of pts) zc = Math.max(zc, p.z + margin * Math.max(Math.abs(p.x - c.x), Math.abs(p.y - c.y)) / t);
  const cam = new THREE.PerspectiveCamera(fov, 1, 1, 1e5);
  cam.position.set(c.x, c.y, zc);
  cam.lookAt(c.x, c.y, c.z - 1);
  cam.updateMatrixWorld(); cam.updateProjectionMatrix();
  return cam;
}

/** View of the square reference frame: output `w` px wide, cropped to NDC rect. */
function cropView(base, ndc, w) {
  const bw = ndc.x1 - ndc.x0, bh = ndc.y1 - ndc.y0;
  const h = Math.round((w * bh) / bw);
  const F = (w * 2) / bw;
  return { base, F, ox: ((ndc.x0 + 1) / 2) * F, oy: ((1 - ndc.y1) / 2) * F, w, h };
}

class Tracer {
  constructor() {
    this.canvas = document.createElement('canvas');
    this.renderer = new THREE.WebGLRenderer({ canvas: this.canvas, antialias: false, alpha: true, preserveDrawingBuffer: true, powerPreference: 'high-performance' });
    this.renderer.setPixelRatio(1);
    this.pt = new WebGLPathTracer(this.renderer);
    this.pt.renderDelay = 0; this.pt.minSamples = 0; this.pt.fadeDuration = 0;
    this.pt.renderToCanvas = false; this.pt.rasterizeScene = false; this.pt.dynamicLowRes = false;
    this.pt.textureSize.set(2048, 2048);
    this.pt.bounces = 6; this.pt.transmissiveBounces = 6; this.pt.filterGlossyFactor = 0.5;
    this.pt.tiles.set(1, 1);
    this.tile = 256;
    this.samplesRestart();
  }
  /**
   * With stable noise, every reset (one per tile) must restart one and the same well-shuffled sample
   * sequence. The tracer's stratified samples are shared by every pixel of a frame, so whatever error
   * they leave is correlated over the whole tile: one sequence for all tiles keeps that error the same
   * everywhere (it runs straight across tile edges), where a fresh sequence per tile gives each tile its
   * own faint cast, which shows as a seam. The library's own reset rewinds the strata unshuffled, which
   * leaves the 3rd and 4th dimension of the first few hundred samples in a narrow band, so it is
   * replaced: rebuild the sampler from seed 0 (building shuffles it), in the layout the renderer asks for.
   */
  samplesRestart() {
    const m = this.pt._pathTracer.material, tex = m.stratifiedTexture;
    if (!tex || !tex.generator || typeof tex.init !== 'function') throw new Error('three-gpu-pathtracer: stratified sampler not where expected');
    this.layout = () => [20, m.bounces + m.transmissiveBounces + 5]; // as PathTracingRenderer's renderTask
    tex.reset = () => { tex.generator.seed = 0; tex.sampler = null; tex.init(...this.layout()); };
  }
  load(scene, cam) { this.pt.setScene(scene, cam); }
  /** Render view `v` in square tiles (each its own small progressive render: no GPU watchdog, exact accumulation). */
  async run(v, spp, label) {
    const { renderer, pt, tile } = this;
    if (!pt.stableNoise) throw new Error('tiles need stable noise (see samplesRestart)');
    const tex = pt._pathTracer.material.stratifiedTexture;
    const { w, h } = v, out = new Float32Array(w * h * 4);
    const T = Math.min(tile, Math.max(w, h));
    const gl = renderer.getContext();
    const t0 = performance.now(); let last = t0;
    renderer.setSize(T, T, false);
    const cam = v.base.clone();
    const buf = new Float32Array(T * T * 4);
    const nx = Math.ceil(w / T), ny = Math.ceil(h / T);
    for (let ty = 0; ty < ny; ty++) for (let tx = 0; tx < nx; tx++) {
      cam.aspect = 1;
      cam.setViewOffset(v.F, v.F, v.ox + tx * T, v.oy + ty * T, T, T);
      cam.updateProjectionMatrix(); cam.updateMatrixWorld();
      pt.setCamera(cam);
      pt.reset();
      let n = 0;
      while (pt.samples < spp) {
        pt.renderSample(); gl.finish(); n++;
        if (n % 2 === 0) await sleep(0);
        const now = performance.now();
        if (now - last > 5000) { log(`  ${label}: tile ${ty * nx + tx + 1}/${nx * ny} ${pt.samples}/${spp} spp, ${((now - t0) / 1000).toFixed(0)} s`); last = now; }
      }
      const [lh, lw] = this.layout();
      if (tex.image.height !== lh || tex.image.width !== lw) throw new Error(`stratified sampler is ${tex.image.width}x${tex.image.height}, expected ${lw}x${lh}`);
      renderer.readRenderTargetPixels(pt._pathTracer.target, 0, 0, T, T, buf);
      for (let y = 0; y < T && ty * T + y < h; y++) for (let x = 0; x < T && tx * T + x < w; x++) {
        const src = ((T - 1 - y) * T + x) * 4, dst = ((ty * T + y) * w + tx * T + x) * 4;
        out[dst] = buf[src]; out[dst + 1] = buf[src + 1]; out[dst + 2] = buf[src + 2]; out[dst + 3] = buf[src + 3];
      }
    }
    return { data: out, w, h, seconds: (performance.now() - t0) / 1000, samples: spp };
  }
}

function toB64(u8) {
  let s = ''; const CH = 0x8000;
  for (let i = 0; i < u8.length; i += CH) s += String.fromCharCode.apply(null, u8.subarray(i, i + CH));
  return btoa(s);
}

/** Render one subject: pass O (object), A (object + floor), B (floor), then composite. */
async function renderSubject(job, tracer, env, texRes) {
  const stats = { job: job.name };
  const t0 = performance.now();
  const S = await buildSubject(job, texRes);
  stats.buildSeconds = (performance.now() - t0) / 1000;
  const scene = new THREE.Scene();
  scene.environment = env; scene.environmentIntensity = job.envIntensity ?? 1; scene.background = null;
  scene.add(S.root);

  const pts = framingPoints(S.root, S.hull, S.floorY);
  const base = frameCamera(pts, job.fov || 22, 1.12);

  const objMats = new Set();
  S.subject.traverse((o) => { if (o.isMesh) for (const m of [].concat(o.material)) objMats.add(m); });
  const setMatte = (on) => { for (const m of objMats) m.matte = on; };
  const pt = tracer.pt;
  /**
   * O: object colour + coverage (floor matte = invisible to the camera, still bounces light).
   * A: floor with the object's shadow (object matte: its pixels are skipped, it still casts / occludes).
   * B: the same floor without the object. A and B use identical random numbers, so the far field
   *    cancels exactly and only real shadow survives in the ratio. Both are low-frequency and
   *    rendered at `shadowScale` of the resolution.
   * Every pass runs with stable noise, so every tile restarts one sample sequence (no seams: see
   * Tracer.samplesRestart).
   */
  const passes = async (view, vs, spp, tag) => {
    const out = {};
    pt.stableNoise = true;
    S.floor.visible = true; S.subject.visible = true; S.floor.material.matte = true; setMatte(false);
    tracer.load(scene, view.base);
    if (spp.O) out.O = await tracer.run(view, spp.O, `${tag}-O`);
    S.floor.material.matte = false; setMatte(true); pt.updateMaterials();
    out.A = await tracer.run(vs, spp.A, `${tag}-A`);
    S.subject.visible = false; setMatte(false);
    tracer.load(scene, view.base);
    out.B = await tracer.run(vs, spp.B, `${tag}-B`);
    S.subject.visible = true;
    return out;
  };

  // phase 1: low-res, find the real extent of object + shadow
  const w1 = 520;
  const v1 = cropView(base, { x0: -1, x1: 1, y0: -1, y1: 1 }, w1);
  const p1 = await passes(v1, v1, { O: 16, A: 24, B: 24 }, 'p1');
  const c1 = composite(p1, { ...job.look, shadowBlur: 6 });
  let x0 = w1, x1 = -1, y0 = w1, y1 = -1;
  for (let y = 0; y < w1; y++) for (let x = 0; x < w1; x++) if (c1.alpha[y * w1 + x] > 0.05) { if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y; }
  const pad = (job.margin ?? 0.05) * Math.max(x1 - x0, y1 - y0);
  x0 -= pad; x1 += pad + 1; y0 -= pad; y1 += pad + 1;
  const ndc = { x0: (x0 / w1) * 2 - 1, x1: (x1 / w1) * 2 - 1, y1: 1 - (y0 / w1) * 2, y0: 1 - (y1 / w1) * 2 };
  stats.ndc = ndc;

  // phase 2: final
  const view = cropView(base, ndc, job.width || 1600);
  const { w, h } = view;
  stats.size = [w, h];
  const vs = cropView(base, ndc, Math.round(view.w * (job.shadowScale || 0.5)));
  const p2 = await passes(view, vs, job.spp, 'final');
  stats.seconds = { O: p2.O.seconds, A: p2.A.seconds, B: p2.B.seconds };
  stats.samples = { O: p2.O.samples, A: p2.A.samples, B: p2.B.samples };
  if (job.denoise !== false) p2.O = bilateral(p2.O, job.denoise || {});
  const c = composite(p2, job.look);
  const res = { final: encode(c.final, w, h), shadowOnly: encode(c.shadowOnly, w, h), object: encode(c.object, w, h), floorA: encode(c.floorA, vs.w, vs.h), floorB: encode(c.floorB, vs.w, vs.h) };
  const passesOut = {};
  for (const [k, v] of Object.entries(res)) passesOut[k] = { w: k.startsWith('floor') ? vs.w : w, h: k.startsWith('floor') ? vs.h : h, b64: toB64(v) };
  stats.totalSeconds = (performance.now() - t0) / 1000;
  return { passes: passesOut, stats };
}

/**
 * Quick look at a job before path tracing it: a plain raster render with the same camera and frame
 * (phase 1's full square frame), and each composite part alone as a white silhouette, for checking
 * that no part covers another.
 */
window.previewJob = async (job) => {
  await loadFonts();
  const W = job.previewWidth || 900;
  const S = await buildSubject({ ...job, noFlatten: true }, 1024);
  const scene = new THREE.Scene();
  const pm = new THREE.PMREMGenerator(previewRenderer());
  scene.environment = pm.fromEquirectangular(makeStudioEnv(512, 256)).texture;
  S.floor.visible = false;
  scene.add(S.root);
  const cam = frameCamera(framingPoints(S.root, S.hull, S.floorY), job.fov || 22, 1.12);
  const R = previewRenderer();
  R.setSize(W, W, false);
  const grab = () => { R.render(scene, cam); return R.domElement.toDataURL('image/png').split(',')[1]; };
  const preview = grab();
  const masks = {};
  const parts = S.subject.userData.parts || [];
  if (parts.length) {
    const white = new THREE.MeshBasicMaterial({ color: 0xffffff });
    const saved = new Map();
    S.subject.traverse((o) => { if (o.isMesh) { saved.set(o, o.material); o.material = white; } });
    scene.environment = null;
    for (const part of parts) {
      for (const other of parts) other.group.visible = other === part;
      masks[part.name] = grab();
    }
    for (const other of parts) other.group.visible = true;
    for (const [o, m] of saved) o.material = m;
  }
  return { preview, masks, w: W, h: W };
};
let rasterR = null;
function previewRenderer() {
  if (!rasterR) {
    rasterR = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
    rasterR.setPixelRatio(1);
    rasterR.toneMapping = THREE.NeutralToneMapping;
    rasterR.outputColorSpace = THREE.SRGBColorSpace;
    rasterR.setClearColor(0x000000, 0);
  }
  return rasterR;
}

let shared = null;
window.renderJob = async (job) => {
  if (!shared) {
    await loadFonts();
    shared = { tracer: new Tracer(), env: makeStudioEnv(2048, 1024) };
  }
  const res = await renderSubject(job, shared.tracer, shared.env, job.texRes || 2048);
  return res;
};
/** Geometry audit of every model (see audit.js), exploded and not. */
window.auditModels = async () => {
  await loadFonts();
  const models = await buildModels(['pcb', 'chip', 'device', 'laptop', 'phone'], 512);
  const out = [];
  for (const [name, m] of Object.entries(models)) for (const e of [0, 1]) {
    m.setExplode(e); m.group.updateMatrixWorld(true);
    out.push(...auditGroup(`${name}@${e}`, m.group));
  }
  return out;
};
window.__ready = true;
