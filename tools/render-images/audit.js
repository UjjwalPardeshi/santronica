/*
 * Geometry audit for the 3D models (run by render.py --audit). A path tracer shades a surface by
 * which way it faces, so a part built inside-out (its faces wound inward, e.g. a lathe profile
 * drawn top-down) renders see-through, although the old rasteriser hid it. A closed mesh wound
 * inward has a negative signed volume; an instance whose matrix mirrors (determinant < 0) flips
 * the winding too. Open meshes (planes, decals) have no meaningful volume and are reported apart.
 */
import * as THREE from 'three';

const _a = new THREE.Vector3(), _b = new THREE.Vector3(), _c = new THREE.Vector3();

/** Signed volume and surface area of a geometry (mm^3, mm^2), from its triangles' winding. */
function volumeAndArea(geo) {
  const p = geo.attributes.position, idx = geo.index;
  const n = idx ? idx.count : p.count;
  const groups = geo.groups.length ? geo.groups : [{ start: 0, count: n }];
  let vol = 0, area = 0;
  for (const g of groups) for (let i = g.start; i < g.start + g.count; i += 3) {
    const i0 = idx ? idx.getX(i) : i, i1 = idx ? idx.getX(i + 1) : i + 1, i2 = idx ? idx.getX(i + 2) : i + 2;
    _a.fromBufferAttribute(p, i0); _b.fromBufferAttribute(p, i1); _c.fromBufferAttribute(p, i2);
    vol += _a.dot(new THREE.Vector3().crossVectors(_b, _c)) / 6;
    area += new THREE.Vector3().crossVectors(_b.clone().sub(_a), _c.clone().sub(_a)).length() / 2;
  }
  return { vol, area };
}

/** One line per suspicious mesh in `group`: inward-wound closed meshes and mirrored instances. */
export function auditGroup(label, group) {
  const out = [];
  group.traverse((o) => {
    if (!o.isMesh || !o.geometry || !o.geometry.attributes.position) return;
    const geo = o.geometry;
    geo.computeBoundingBox();
    const s = geo.boundingBox.getSize(new THREE.Vector3());
    const { vol, area } = volumeAndArea(geo);
    // A closed solid's |volume| is a fair share of its box; an open surface's is near zero.
    const boxVol = Math.max(1e-9, s.x * s.y * s.z);
    const solid = Math.abs(vol) > 0.05 * boxVol && area > 0;
    const name = `${label}/${o.name || geo.type}${o.isInstancedMesh ? `[${o.count}]` : ''}`;
    if (solid && vol < 0) out.push({ name, issue: 'inside-out (negative volume)', ratio: +(vol / boxVol).toFixed(3) });
    if (o.isInstancedMesh) {
      const m = new THREE.Matrix4();
      let mirrored = 0;
      for (let i = 0; i < o.count; i++) { o.getMatrixAt(i, m); if (m.determinant() < 0) mirrored++; }
      if (mirrored) out.push({ name, issue: `${mirrored} mirrored instance(s) (winding flipped)` });
    }
    const world = o.matrixWorld.determinant();
    if (world < 0) out.push({ name, issue: 'mirrored by its transform (winding flipped)' });
  });
  return out;
}
