/* Procedural studio environment (equirect, linear half-float): soft boxes on a dim gradient. */
import * as THREE from 'three';

const norm = (v) => { const l = Math.hypot(...v); return v.map((x) => x / l); };
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const sstep = (a, b, x) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t); };

/** A rectangular light: direction (from the object), half sizes (tangent units), edge softness, radiance, tint. */
function softbox({ dir, hw, hh, soft, L, tint = [1, 1, 1], upHint = [0, 1, 0] }) {
  const fwd = norm(dir);
  let right = cross(upHint, fwd); if (Math.hypot(...right) < 1e-3) right = cross([0, 0, 1], fwd);
  right = norm(right);
  const up = cross(fwd, right);
  return { fwd, right, up, hw, hh, soft, L, tint };
}

export const STUDIO = [
  // key: upper-left-front, big and soft
  softbox({ dir: [-0.55, 0.95, 0.75], hw: 0.34, hh: 0.28, soft: 0.16, L: 17, tint: [1.0, 0.96, 0.9] }),
  // overhead wash
  softbox({ dir: [0.05, 1, 0.1], hw: 0.9, hh: 0.9, soft: 0.5, L: 1.1, tint: [0.97, 0.98, 1] , upHint: [0, 0, -1]}),
  // fill: right, lower, big and dim
  softbox({ dir: [0.85, 0.25, 0.65], hw: 0.55, hh: 0.4, soft: 0.4, L: 2.0, tint: [0.92, 0.96, 1.0] }),
  // rim from behind right
  softbox({ dir: [0.45, 0.55, -0.9], hw: 0.14, hh: 0.7, soft: 0.1, L: 16, tint: [0.88, 0.93, 1.0] }),
  // rim from behind left (thin strip)
  softbox({ dir: [-0.8, 0.35, -0.55], hw: 0.1, hh: 0.6, soft: 0.1, L: 9, tint: [0.95, 0.97, 1.0] }),
  // frontal low strip for broad reflections
  softbox({ dir: [-0.1, 0.12, 1.0], hw: 0.9, hh: 0.14, soft: 0.1, L: 1.6, tint: [1, 1, 1] }),
];

export function makeStudioEnv(w = 2048, h = 1024, boxes = STUDIO) {
  const data = new Uint16Array(w * h * 4);
  const f = THREE.DataUtils.toHalfFloat;
  for (let j = 0; j < h; j++) {
    const v = (j + 0.5) / h, theta = (1 - v) * Math.PI; // v=1 is up
    const y = Math.cos(theta), s = Math.sin(theta);
    for (let i = 0; i < w; i++) {
      const phi = ((i + 0.5) / w - 0.5) * 2 * Math.PI;
      const d = [Math.cos(phi) * s, y, Math.sin(phi) * s];
      // background: cool-neutral studio cyc, brighter overhead, dark floor bounce. The two meet in a
      // seamless sweep: a hard horizon would show as a straight line in every glossy surface.
      const up = sstep(-0.1, 0.9, y);
      const k = 0.12 + 0.18 * (1 + Math.min(0, y));
      const sw = sstep(-0.14, 0.1, y);
      let r = 0.9 * k + (0.20 + 0.28 * up - 0.9 * k) * sw;
      let g = 0.88 * k + (0.21 + 0.29 * up - 0.88 * k) * sw;
      let b = 0.86 * k + (0.23 + 0.33 * up - 0.86 * k) * sw;
      for (const bx of boxes) {
        const fd = dot(d, bx.fwd);
        if (fd <= 0.05) continue;
        const px = dot(d, bx.right) / fd, py = dot(d, bx.up) / fd;
        // soft edge: full inside (hw - soft), zero at hw
        const mx = 1 - sstep(bx.hw - bx.soft, bx.hw, Math.abs(px)), my = 1 - sstep(bx.hh - bx.soft, bx.hh, Math.abs(py));
        const a = mx * my;
        if (a <= 0) continue;
        r += bx.L * a * bx.tint[0]; g += bx.L * a * bx.tint[1]; b += bx.L * a * bx.tint[2];
      }
      const o = (j * w + i) * 4;
      data[o] = f(r); data[o + 1] = f(g); data[o + 2] = f(b); data[o + 3] = f(1);
    }
  }
  const tex = new THREE.DataTexture(data, w, h, THREE.RGBAFormat, THREE.HalfFloatType);
  tex.mapping = THREE.EquirectangularReflectionMapping;
  tex.colorSpace = THREE.LinearSRGBColorSpace;
  tex.minFilter = tex.magFilter = THREE.LinearFilter;
  tex.generateMipmaps = false;
  tex.flipY = false;
  tex.needsUpdate = true;
  return tex;
}
