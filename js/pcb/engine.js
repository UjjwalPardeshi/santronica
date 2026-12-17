/*
 * Santronica — the 3D engine behind the floating objects (the PCB, a phone, a laptop, an FPGA,
 * a field device). It builds the models, gets their textures and shaders onto the GPU, then draws
 * whichever object the page's slots ask for, following the scroll.
 *
 * It never touches the DOM, so it can run inside a Web Worker on an OffscreenCanvas, where none of
 * its work can hold up the page's scrolling or input (pcb3d.js decides where it runs). On the main
 * thread the same boot runs as many short tasks instead.
 *
 * Boot, all while the canvas is still invisible (every slot shows its still image meanwhile):
 * renderer, studio environment, models (one per task, the board's textures one channel per task),
 * texture uploads, shader programs (compiled in the background where the driver can, and waited
 * for without blocking), then one hidden frame per object so the shadow shaders and geometry
 * buffers exist too. Only then is the first frame shown, so nothing compiles or uploads while
 * anyone is watching.
 *
 * Messages in (handle): layout {vw, vh, scrollX, scrollY, slots}, scroll {x, y}, pointer {x, y},
 * visible {on}, freeze {on}, shown (html.pcb-live is on), snap {id}, info {id}.
 * Messages out (post): opacity {v}, live, settled {v}, state {info}, reply {id, info}, hud {text},
 * fail {msg, context} (context: no WebGL context could be made here).
 */
import * as THREE from '../vendor/three/three.module.min.js';
import { createStage, naturalViewPx } from './scene.js?v=4';
import { PcbModel } from './board.js?v=3';
import { boardTextureJobs } from './textures.js?v=3';
import { Choreo, poseQuaternion, ANGLES } from './choreo.js?v=4';
import { Spring } from './spring.js?v=3';
import { Ensemble } from './ensemble.js?v=3';
import { COMPOSITES } from './cast.js?v=3';
import { unifyMaterials } from './unify.js?v=4';

// Yield to the event loop between steps: scheduler.yield() where there is one (no 4 ms timer clamp,
// and on the main thread input and rendering still go first), else a zero timeout.
const nextTask = () => (globalThis.scheduler && typeof globalThis.scheduler.yield === 'function'
  ? globalThis.scheduler.yield()
  : new Promise((r) => setTimeout(r, 0)));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const clamp01 = (x) => Math.min(1, Math.max(0, x));
const smoother = (x) => x * x * x * (x * (x * 6 - 15) + 10);
const errText = (err) => String(err && err.message ? err.message : err);
// Dedicated workers have requestAnimationFrame in Chrome and Firefox; fall back to a 60 Hz timer.
const raf = typeof requestAnimationFrame === 'function' ? (f) => requestAnimationFrame(f) : (f) => setTimeout(() => f(performance.now()), 16);
const caf = typeof cancelAnimationFrame === 'function' ? (id) => cancelAnimationFrame(id) : (id) => clearTimeout(id);

// The idle float and the pointer tilt fade in over FLOAT_RAMP seconds, starting FLOAT_DELAY seconds
// after the page shows the live scene (html.pcb-live, reported back as 'shown'): by then the stills
// have faded out (0.8 s delay + 0.4 s, see .pcb-poster in sections.css), so the live scene takes
// over from the still it appeared under exactly where it left off. The camera then eases from that
// still's camera (data-pcb-camera on its image, see slots.js) to the window's own.
const FLOAT_DELAY = 1.35;
const FLOAT_RAMP = 2;

/** Every texture a model's materials use (each one is uploaded to the GPU separately). */
function texturesOf(group) {
  const seen = new Set();
  group.traverse((o) => {
    if (!o.isMesh) return;
    for (const m of [].concat(o.material)) for (const v of Object.values(m)) if (v && v.isTexture) seen.add(v);
  });
  return [...seen];
}

/** The models the page needs, in page order (composites expand to their parts), plus the fallback board. */
function neededModels(slotModels) {
  const order = [];
  for (const name of slotModels) {
    for (const part of COMPOSITES[name] ? COMPOSITES[name].map((p) => p.model) : [name]) if (!order.includes(part)) order.push(part);
  }
  if (!order.includes('pcb')) order.push('pcb');
  return order;
}

/**
 * Wait until the GPU has compiled every new shader program, without blocking where the driver
 * compiles in the background (KHR_parallel_shader_compile). Then read each one's uniforms, one
 * program per task: that first read is what would block on an unfinished program. `seen` holds
 * the programs already done.
 */
async function programsReady(renderer, parallel, seen, isLost) {
  const fresh = renderer.info.programs.filter((p) => !seen.has(p));
  if (parallel) {
    const t0 = performance.now();
    while (fresh.some((p) => !p.isReady()) && performance.now() - t0 < 30000) {
      if (isLost()) throw new Error('WebGL context lost');
      await sleep(16);
    }
  }
  for (const p of fresh) {
    if (isLost()) throw new Error('WebGL context lost');
    p.getUniforms(); seen.add(p); await nextTask();
  }
}

export function createEngine({ canvas, post, env }) {
  const coarse = !!env.coarse, finePointer = !!env.finePointer;
  const DEBUG = !!env.debug, POSTER = !!env.poster;
  const view = { vw: env.vw, vh: env.vh, sx: env.scrollX || 0, sy: env.scrollY || 0, slots: env.slots || [] };
  const pointer = { x: 0.5, y: 0.5 };
  let visible = env.visible !== false, frozen = false;
  let running = null;   // the live scene's hooks, once the boot is done
  const waiting = [];   // snap / info requests that arrived during the boot

  const T = { start: performance.now() };
  const mark = (k) => { T[k] = Math.round(performance.now() - T.start); };

  function handle(msg) {
    switch (msg && msg.t) {
      case 'layout':
        view.vw = msg.vw; view.vh = msg.vh; view.sx = msg.scrollX; view.sy = msg.scrollY; view.slots = msg.slots || [];
        if (running) running.layout();
        break;
      case 'scroll': view.sx = msg.x; view.sy = msg.y; break;
      case 'pointer': pointer.x = msg.x; pointer.y = msg.y; break;
      case 'visible': visible = !!msg.on; if (running) running.resume(); break;
      case 'freeze': frozen = !!msg.on; break;
      case 'shown': if (running) running.shown(); break;
      case 'snap': case 'info': if (running) running.request(msg); else waiting.push(msg); break;
      default: break;
    }
  }

  boot().catch((err) => post({ t: 'fail', msg: errText(err), context: !!(err && err.context) }));
  return { handle };

  async function boot() {
    const small = () => view.vw < 768;
    let dpr = Math.min(env.dpr || 1, coarse ? 1.5 : 2);
    let S;
    try { S = createStage(canvas, { dpr }); }
    catch (err) { const e = new Error(`no WebGL context: ${errText(err)}`); e.context = true; throw e; }
    const R = S.renderer;
    // Watch for a lost context from the start: a boot that carried on regardless would go live blank.
    let lostDuringBoot = false;
    if (canvas.addEventListener) canvas.addEventListener('webglcontextlost', () => { lostDuringBoot = true; }, { once: true });
    const isLost = () => lostDuringBoot || R.getContext().isContextLost();
    S.resize(view.vw, view.vh);
    S.setView(naturalViewPx(view.vh));
    const parallel = R.extensions.has('KHR_parallel_shader_compile');
    mark('renderer');
    await nextTask();
    await S.addEnvironment(parallel);
    mark('environment');

    // ---- models, one per task, in page order
    const aniso = Math.min(8, R.capabilities.getMaxAnisotropy());
    const texRes = small() || coarse ? 1024 : 2048;
    const palette = env.palette || 'green';
    const FACTORIES = {
      phone: async () => new (await import('./models/phone.js?v=3')).PhoneModel({ texRes, anisotropy: aniso }),
      laptop: async () => new (await import('./models/laptop.js?v=3')).LaptopModel({ texRes, anisotropy: aniso }),
      chip: async () => new (await import('./models/chip.js?v=3')).ChipModel({ texRes, anisotropy: aniso }),
      device: async () => new (await import('./models/device.js?v=3')).DeviceModel({ texRes, anisotropy: aniso }),
    };
    const models = {};
    for (const name of neededModels(env.models || [])) {
      if (name !== 'pcb' && !FACTORIES[name]) continue;
      await nextTask();
      try {
        if (name === 'pcb') {
          const { result, jobs } = boardTextureJobs({ res: texRes, palette, anisotropy: aniso });
          for (const job of jobs) { job(); await nextTask(); }
          models.pcb = new PcbModel({ texRes, palette, anisotropy: aniso, textures: result });
        } else models[name] = await FACTORIES[name]();
        mark(`built:${name}`);
      } catch (err) {
        console.warn(`[pcb] ${name} model unavailable, its slots show the board:`, errText(err));
      }
    }
    if (!models.pcb) throw new Error('board model failed to build');
    unifyMaterials(Object.values(models).map((m) => m.group)); // fewer shader programs, same pixels

    // ---- textures to the GPU, one per task
    for (const model of Object.values(models)) for (const tex of texturesOf(model.group)) { R.initTexture(tex); await nextTask(); }
    mark('uploaded');

    // ---- every shader program: all models on stage at once, compiled together
    const all = new THREE.Group();
    for (const model of Object.values(models)) all.add(model.group);
    S.scene.add(all);
    const seen = new Set();
    R.compile(S.scene, S.camera);
    await programsReady(R, parallel, seen, isLost);
    S.scene.remove(all);
    mark('compiled');

    const cast = new Ensemble(models, COMPOSITES);
    S.scene.add(cast.holder);
    const has = (name) => cast.has(name);

    // ---- one hidden frame per object (the canvas is still transparent): the shadow-map shaders
    // compile and the geometry buffers upload here, not on the first frame anyone sees.
    const entries = [...new Set([...(env.models || []), 'pcb'])].filter(has);
    for (const name of entries) {
      cast.show(name);
      const h = cast.holder, r = cast.radius(name) || 1;
      h.position.set(0, 0, 0);
      h.quaternion.identity();
      h.scale.setScalar((Math.min(view.vw, view.vh) * 0.35 * S.unitsPerPx()) / r);
      S.aimLights(h.position, h.scale.x * r);
      R.render(S.scene, S.camera);
      await nextTask();
      // Programs made by that frame (shadow depth) finish here too, before the next object.
      await programsReady(R, parallel, seen, isLost);
    }
    if (isLost()) throw new Error('WebGL context lost');
    mark('warmed');

    run({ S, R, cast, has, models, dpr });
  }

  /** The live scene: springs follow the scroll target, one frame per display refresh. */
  function run({ S, R, cast, has, models, dpr: startDpr }) {
    let dpr = startDpr;
    const small = () => view.vw < 768;
    const choreo = new Choreo({ hull: (name, e) => cast.hull(has(name) ? name : 'pcb', e), travelOpacity: small() || coarse ? 0.1 : 0.16 });
    let shown = null;

    // Springs (critically damped). Position/size are CSS px; angles degrees.
    const sp = {};
    for (const k of ['x', 'y', 's', 'ox', 'oy', ...ANGLES, 'explode', 'opacity']) sp[k] = new Spring(0, k === 'opacity' ? 0.5 : 0.44);
    const tilt = { x: new Spring(0, 0.7), y: new Spring(0, 0.7) };
    const snapAll = () => { for (const k in sp) sp[k].snap(); tilt.x.snap(); tilt.y.snap(); };

    let clock = 0, shownAt = null;
    /** Seconds since the page showed the live scene (-1 until it has). */
    const sinceShown = () => (shownAt === null ? -1 : clock - shownAt);
    /** 0 → 1: how much of the idle float and the pointer tilt is on (see FLOAT_DELAY). */
    const amp = () => (POSTER || shownAt === null ? 0 : smoother(clamp01((sinceShown() - FLOAT_DELAY) / FLOAT_RAMP)));

    // Camera: the window's own (axis at the viewport's centre, naturalViewPx), or, while the scene
    // takes over from a slot's still, that still's camera (data-pcb-camera: relative to the slot's
    // fitted box, so it is the same view at any size). `take` blends between them: 1 at the first
    // frame when the object rests in a slot with a still, easing to 0 once the stills have gone
    // (FLOAT_DELAY) or as soon as the object leaves that slot. ?pcbposter holds each slot's still
    // camera while the object rests there (that is how the stills are rendered).
    const take = new Spring(0, 1.2);
    let takeSlot = null; // name of the slot whose still camera is in use
    /** The slot the object rests in (before its flight to the next one starts), or null mid-flight. */
    const restingSlot = () => {
      const l = choreo.last;
      if (!l.pair) return null;
      const name = l.e === 0 ? l.pair[0] : l.e === 1 ? l.pair[l.pair.length - 1] : null;
      return name ? choreo.slots.find((s) => s.name === name) || null : null;
    };
    const stepTake = (dt) => {
      const rest = restingSlot();
      if (POSTER) {
        takeSlot = rest && rest.still ? rest.name : null;
        take.target = takeSlot ? 1 : 0; take.snap();
        return;
      }
      if (!takeSlot) return;
      take.target = rest && rest.name === takeSlot && sinceShown() < FLOAT_DELAY ? 1 : 0;
      take.step(dt);
      if (take.target === 0 && take.value < 0.0005) { takeSlot = null; take.value = 0; take.snap(); }
    };
    const applied = { px: -1, x: NaN, y: NaN };
    const syncView = (force) => {
      let px = naturalViewPx(view.vh), ax = view.vw / 2, ay = view.vh / 2;
      const k = clamp01(take.value);
      const slot = k > 0 && takeSlot ? choreo.slots.find((s) => s.name === takeSlot) : null;
      if (slot && slot.still) {
        const F = slot.bw * slot.s, cam = slot.still; // the object's fitted width there, CSS px
        px += (cam.distance * F - px) * k;
        ax += (slot.cx - view.sx - cam.x * F - ax) * k;
        ay += (slot.cy - view.sy - cam.y * F - ay) * k;
      }
      const refit = force || Math.abs(px - applied.px) > 0.01;
      if (!refit && Math.abs(ax - applied.x) < 0.01 && Math.abs(ay - applied.y) < 0.01) return;
      applied.px = px; applied.x = ax; applied.y = ay;
      S.setView(px, ax, ay);
      if (refit) choreo.setSlots(view.slots, S.unitsPerPx());
    };

    let measured = false;
    let dirty = true; // the canvas was resized (which clears it): the next frame must draw
    const layout = () => {
      S.resize(view.vw, view.vh);
      dirty = true;
      choreo.travelOpacity = small() || coarse ? 0.1 : 0.16;
      syncView(true);
      measured = true;
    };

    const setTargets = () => {
      const t = choreo.target(view.sx, view.sy, view.vw, view.vh);
      if (!t) return null;
      for (const k of Object.keys(sp)) sp[k].target = t[k];
      // A different object is due: fade out first, swap once it is (almost) invisible.
      const next = has(t.model) ? t.model : 'pcb';
      if (shown === null) { cast.show(next); shown = next; }
      else if (next !== shown) {
        sp.opacity.target = 0;
        if (sp.opacity.value < 0.02) { cast.show(next); shown = next; }
      }
      const k = finePointer ? amp() : 0;
      tilt.x.target = (pointer.y - 0.5) * -5 * k;
      tilt.y.target = (pointer.x - 0.5) * 7 * k;
      return t;
    };

    const q = new THREE.Quaternion(), qt = new THREE.Quaternion(), eul = new THREE.Euler();
    const center = new THREE.Vector3();
    const pose = {};
    let lastOp = -1;
    const apply = () => {
      const upp = S.unitsPerPx(), axis = S.axis();
      const f = amp();
      const bob = Math.sin((clock * 2 * Math.PI) / 6.2) * 0.012 * 100 * sp.s.value * f;
      for (const k of ANGLES) pose[k] = sp[k].value;
      pose.rx += Math.sin((clock * 2 * Math.PI) / 7.4) * 1.2 * f;
      pose.spin += Math.sin((clock * 2 * Math.PI) / 9.3 + 1) * 1.5 * f;
      pose.rz += Math.sin((clock * 2 * Math.PI) / 11.1 + 2) * 0.5 * f;
      poseQuaternion(pose, q);
      eul.set(tilt.x.value * (Math.PI / 180), tilt.y.value * (Math.PI / 180), 0, 'XYZ');
      q.premultiply(qt.setFromEuler(eul));

      const scale = sp.s.value * upp;
      const holder = cast.holder;
      holder.quaternion.copy(q);
      holder.scale.setScalar(Math.max(scale, 1e-4));
      holder.position.set((sp.x.value - axis.x) * upp - sp.ox.value * scale, -(sp.y.value + bob - axis.y) * upp - sp.oy.value * scale, 0);
      cast.setExplode(clamp01(sp.explode.value));
      center.copy(holder.position);
      S.aimLights(center, scale * cast.radius(shown));
      // The page owns the canvas element, so it applies the opacity (posted only when it changes).
      let op = clamp01(sp.opacity.value);
      if (op > 0.996) op = 1; else if (op < 0.004) op = 0;
      if (Math.abs(op - lastOp) > 0.004 || ((op === 0 || op === 1) && op !== lastOp)) { lastOp = op; post({ t: 'opacity', v: Math.round(op * 1000) / 1000 }); }
    };

    const onScreen = () => {
      const half = 1.25 * cast.radius(shown) * sp.s.value;
      return sp.y.value + half > -40 && sp.y.value - half < view.vh + 40 && sp.opacity.value > 0.01;
    };
    const allSettled = () => Object.values(sp).every((s) => s.settled(0.01)) && tilt.x.settled(0.01) && tilt.y.settled(0.01);

    const info = () => ({
      mode: env.worker ? 'worker' : 'inline',
      drawCalls: R.info.render.calls,
      triangles: R.info.render.triangles,
      programs: R.info.programs.length,
      slots: choreo.slots.map((s) => s.name),
      /** Where each slot's object is drawn at rest: fitted box in document px (for layout tests). */
      fits: choreo.slots.map((s) => ({ name: s.name, model: s.model, cx: s.cx, cy: s.cy, w: s.bw * s.s, h: s.bh * s.s, slotW: s.w, slotH: s.h })),
      activePair: choreo.last.pair,
      shown,
      models: Object.keys(models),
      t: choreo.last.t,
      dpr,
      timings: { ...T },
      /** When the timings start, in ms since the Unix epoch (to line them up with the page's clock). */
      epoch: performance.timeOrigin + T.start,
    });

    // Adaptive resolution: step the DPR down if frames stay slow.
    let slowFrames = 0;
    const adapt = (dt) => {
      if (dt > 0.024) slowFrames++; else slowFrames = Math.max(0, slowFrames - 1);
      if (slowFrames > 90 && dpr > 1) { dpr = Math.max(1, dpr - 0.25); R.setPixelRatio(dpr); S.resize(view.vw, view.vh); dirty = true; slowFrames = 0; }
    };

    let hudT = performance.now(), frames = 0;
    const hud = (now) => {
      frames++;
      if (now - hudT < 500) return;
      const fps = Math.round((frames * 1000) / (now - hudT)); frames = 0; hudT = now;
      const c = choreo.last;
      post({ t: 'hud', text: `mode  ${env.worker ? 'worker' : 'inline'}\npair  ${c.pair ? c.pair.join(' → ') : '-'}\nshow  ${shown}\nt     ${c.t.toFixed(3)}\nfps   ${fps}\ndpr   ${dpr}\ncalls ${R.info.render.calls}  tris ${R.info.render.triangles}\ntake  ${take.value.toFixed(3)} (${takeSlot || '-'})  float ${amp().toFixed(3)}  shown ${sinceShown().toFixed(2)}s` });
    };

    let rafId = 0, loop = false, last = performance.now(), firstFrame = true, lost = false, wasSettled = null, tick = 0;
    const frame = (now) => {
      if (lost || !visible) { loop = false; return; }
      rafId = raf(frame);
      const dt = Math.min(0.05, (now - last) / 1000); last = now;
      if (!measured || (frozen && !firstFrame)) return;
      clock += dt;
      stepTake(dt);
      syncView(false);
      if (!setTargets()) return;
      for (const k in sp) sp[k].step(dt);
      tilt.x.step(dt); tilt.y.step(dt);
      const settled = allSettled();
      if (settled !== wasSettled) { wasSettled = settled; post({ t: 'settled', v: settled }); }
      apply();
      // At rest only the slow idle float moves (well under a pixel per frame), so draw every other
      // frame there: half the GPU work, which leaves the GPU to the page, with no visible change.
      const skip = settled && !firstFrame && !dirty && (++tick & 1) === 1;
      if ((onScreen() || firstFrame) && !skip) {
        R.render(S.scene, S.camera);
        dirty = false;
        if (firstFrame) mark('firstRender');
        else adapt(dt);
      }
      if (firstFrame) {
        firstFrame = false;
        raf(() => {
          post({ t: 'live' });
          post({ t: 'state', info: info() });
          for (const m of waiting.splice(0)) request(m);
        });
      }
      if (DEBUG) hud(now);
    };
    const resume = () => {
      if (loop || lost || !visible) return;
      loop = true; last = performance.now();
      rafId = raf(frame);
    };

    if (canvas.addEventListener) {
      canvas.addEventListener('webglcontextlost', (e) => {
        e.preventDefault();
        lost = true; caf(rafId);
        post({ t: 'fail', msg: 'WebGL context lost' });
      });
    }

    function request(msg) {
      if (msg.t === 'snap' && !lost) {
        layout(); setTargets();
        stepTake(0);
        if (takeSlot) take.snap();
        syncView(true); setTargets();
        const t = choreo.target(view.sx, view.sy, view.vw, view.vh);
        if (t && has(t.model) && t.model !== shown) { cast.show(t.model); shown = t.model; sp.opacity.target = t.opacity; }
        snapAll();
        apply();
        R.render(S.scene, S.camera);
      }
      post({ t: 'reply', id: msg.id, info: info() });
    }

    // ---- first frame
    layout();
    const t0 = setTargets();
    // Resting in a slot with a still, that still is showing exactly this pose, seen by its camera:
    // appear the same, at full size and opacity, underneath it, so the hand-over can't be seen.
    // Mid-flight, materialise: start a little small and transparent, and settle with the springs.
    const rest = t0 ? restingSlot() : null;
    const underStill = !!(rest && rest.still);
    if (underStill) { takeSlot = rest.name; take.target = 1; take.snap(); syncView(true); setTargets(); }
    snapAll();
    if (!underStill) { sp.s.value *= 0.92; sp.opacity.value = 0; }
    apply();
    mark('ready');

    running = {
      layout: () => { layout(); post({ t: 'state', info: info() }); },
      resume,
      shown: () => { if (shownAt === null) shownAt = clock; },
      request: (msg) => { if (firstFrame) waiting.push(msg); else request(msg); },
    };
    resume();
  }
}
