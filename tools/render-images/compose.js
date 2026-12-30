/* Differential shadow compositing + tone mapping (no three.js needed). */
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const sstep = (a, b, x) => { const t = clamp((x - a) / (b - a)); return t * t * (3 - 2 * t); };

function lum(d, i) { return 0.2126 * d[i] + 0.7152 * d[i + 1] + 0.0722 * d[i + 2]; }

/** Separable box blur of `src` (w*h floats) with radius r, 3 iterations (~gaussian). */
function blur(src, w, h, r) {
  let a = Float32Array.from(src), b = new Float32Array(src.length);
  const pass = (inp, out, stride, len, cnt, step) => {
    for (let l = 0; l < cnt; l++) {
      const base = l * (step === 1 ? len : 1);
      let acc = 0;
      const get = (k) => inp[base + Math.min(len - 1, Math.max(0, k)) * step];
      for (let k = -r; k <= r; k++) acc += get(k);
      for (let k = 0; k < len; k++) { out[base + k * step] = acc / (2 * r + 1); acc += get(k + r + 1) - get(k - r); }
    }
  };
  for (let it = 0; it < 3; it++) { pass(a, b, 1, w, h, 1); pass(b, a, w, h, w, w); }
  return a;
}

/** Bilinear sample of a 1-channel field `f` (lw x lh) at full-res pixel (x, y) of a (w x h) image. */
function bilerp(f, lw, lh, x, y, w, h) {
  const fx = Math.min(lw - 1, Math.max(0, ((x + 0.5) / w) * lw - 0.5)), fy = Math.min(lh - 1, Math.max(0, ((y + 0.5) / h) * lh - 0.5));
  const x0 = Math.floor(fx), y0 = Math.floor(fy), x1 = Math.min(lw - 1, x0 + 1), y1 = Math.min(lh - 1, y0 + 1), tx = fx - x0, ty = fy - y0;
  return (f[y0 * lw + x0] * (1 - tx) + f[y0 * lw + x1] * tx) * (1 - ty) + (f[y1 * lw + x0] * (1 - tx) + f[y1 * lw + x1] * tx) * ty;
}

export function composite(p, look = {}) {
  const { O, A, B } = p, w = O ? O.w : A.w, h = O ? O.h : A.h, n = w * h;
  const lw = A.w, lh = A.h, ln = lw * lh;
  const strength = look.shadow ?? 1.6;
  // shadow field at the (low) shadow resolution: 1 - A/B where both exist
  const s = new Float32Array(ln), mk = new Float32Array(ln);
  for (let i = 0; i < ln; i++) {
    if (A.data[i * 4 + 3] > 0.5 && B.data[i * 4 + 3] > 0.5) {
      const lb = lum(B.data, i * 4);
      if (lb > 1e-4) { mk[i] = 1; s[i] = clamp(1 - lum(A.data, i * 4) / lb); }
    }
  }
  // smooth (masked) at low res, then upsample (masked) to the image size
  // two scales: a wide blur for the faint haze (where Monte Carlo noise is relatively large),
  // a narrow one for the dark contact core (keeps its definition)
  const rN = Math.max(1, look.shadowBlur ?? 2), rW = look.shadowBlurWide ?? 7;
  const sN = blur(s, lw, lh, rN), mN = blur(mk, lw, lh, rN), sW = blur(s, lw, lh, rW), mW = blur(mk, lw, lh, rW);
  const sl = new Float32Array(ln);
  for (let i = 0; i < ln; i++) {
    const nar = mN[i] > 0.02 ? sN[i] / mN[i] : 0, wide = mW[i] > 0.02 ? sW[i] / mW[i] : nar;
    const t = sstep(0.2, 0.5, nar);
    sl[i] = wide * (1 - t) + nar * t;
  }
  const alpha = new Float32Array(n);
  const final = new Float32Array(n * 4), object = new Float32Array(n * 4), shadowOnly = new Float32Array(n * 4);
  const floorA = new Float32Array(ln * 4), floorB = new Float32Array(ln * 4);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const i = y * w + x, k = i * 4;
    const a = O ? O.data[k + 3] : 0;
    let sh = bilerp(sl, lw, lh, x, y, w, h);
    sh = clamp((sh - (look.floor ?? 0.03)) / (1 - (look.floor ?? 0.03)));
    sh = Math.min(1, Math.pow(sh, look.curve ?? 1.2) * strength);
    if (look.fade !== false) { // never let the haze reach the frame edge: fade it over the outer 7 %
      const d = Math.min(x, y, w - 1 - x, h - 1 - y) / (0.07 * Math.min(w, h));
      sh *= sstep(0, 1, d);
    }
    const fa = a + sh * (1 - a);
    alpha[i] = fa;
    if (O) {
      final[k] = O.data[k]; final[k + 1] = O.data[k + 1]; final[k + 2] = O.data[k + 2];
      if (fa > 1e-6) { const m = a / fa; final[k] *= m; final[k + 1] *= m; final[k + 2] *= m; }
      object.set(O.data.subarray(k, k + 4), k);
    }
    final[k + 3] = fa;
    shadowOnly[k + 3] = sh * (1 - a);
  }
  floorA.set(A.data); floorB.set(B.data);
  return { final, alpha, object, shadowOnly, floorA, floorB, lw, lh };
}

/**
 * Edge-preserving smoothing of the object's colour (cross-bilateral, in display luminance):
 * removes the last Monte Carlo grain on flat areas, leaves edges and printed detail alone.
 */
export function bilateral(O, { radius = 2, sigmaC = 0.03, sigmaS = 1.4 } = {}) {
  const { w, h, data } = O, n = w * h, g = new Float32Array(n);
  for (let i = 0; i < n; i++) g[i] = Math.pow(Math.min(3, Math.max(0, lum(data, i * 4))), 0.4545);
  const out = new Float32Array(data);
  const ws = []; for (let dy = -radius; dy <= radius; dy++) for (let dx = -radius; dx <= radius; dx++) ws.push([dx, dy, Math.exp(-(dx * dx + dy * dy) / (2 * sigmaS * sigmaS))]);
  const ic = 1 / (2 * sigmaC * sigmaC);
  for (let y = radius; y < h - radius; y++) for (let x = radius; x < w - radius; x++) {
    const i = y * w + x;
    if (data[i * 4 + 3] < 0.98) continue;
    let r = 0, gg = 0, b = 0, sw = 0;
    for (const [dx, dy, wsp] of ws) {
      const j = i + dy * w + dx;
      if (data[j * 4 + 3] < 0.98) continue;
      const d = g[j] - g[i], wt = wsp * Math.exp(-d * d * ic);
      r += data[j * 4] * wt; gg += data[j * 4 + 1] * wt; b += data[j * 4 + 2] * wt; sw += wt;
    }
    out[i * 4] = r / sw; out[i * 4 + 1] = gg / sw; out[i * 4 + 2] = b / sw;
  }
  return { ...O, data: out };
}

const srgb = (c) => (c <= 0.0031308 ? 12.92 * c : 1.055 * Math.pow(c, 1 / 2.4) - 0.055);

/** Khronos PBR Neutral (as three's NeutralToneMapping), then sRGB. */
function neutral(rgb, exposure) {
  let r = rgb[0] * exposure, g = rgb[1] * exposure, b = rgb[2] * exposure;
  const x = Math.min(r, g, b), off = x < 0.08 ? x - 6.25 * x * x : 0.04;
  r -= off; g -= off; b -= off;
  const peak = Math.max(r, g, b), start = 0.76;
  if (peak < start) return [r, g, b];
  const d = 1 - start, np = 1 - (d * d) / (peak + d - start), k = np / peak;
  r *= k; g *= k; b *= k;
  const gg = 1 - 1 / (0.15 * (peak - np) + 1);
  return [r + (np - r) * gg, g + (np - g) * gg, b + (np - b) * gg];
}

export function encode(f, w, h, exposure = 1) {
  const out = new Uint8ClampedArray(w * h * 4);
  for (let i = 0; i < w * h; i++) {
    const k = i * 4, a = f[k + 3];
    const c = neutral([Math.max(0, f[k]), Math.max(0, f[k + 1]), Math.max(0, f[k + 2])], exposure);
    out[k] = srgb(clamp(c[0])) * 255 + 0.5; out[k + 1] = srgb(clamp(c[1])) * 255 + 0.5; out[k + 2] = srgb(clamp(c[2])) * 255 + 0.5;
    out[k + 3] = clamp(a) * 255 + 0.5;
  }
  return new Uint8Array(out.buffer);
}
