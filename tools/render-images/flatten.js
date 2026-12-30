/*
 * Bake the site's models into plain meshes the path tracer can read:
 *  - every InstancedMesh becomes one Mesh (instance matrices baked into the vertices, instance
 *    colours into vertex colours, the board markings' uv * 0.25 + uvOff baked into the uvs);
 *  - invisible material groups (the board edge's hidden side) are dropped;
 *  - bump maps (not supported by the path tracer) become tangent-space normal maps;
 *  - the baked AO map is dropped (the path tracer computes real occlusion).
 */
import * as THREE from 'three';

const _p = new THREE.Vector3(), _n = new THREE.Vector3(), _nm = new THREE.Matrix3();

function expandInstanced(mesh) {
  const g = mesh.geometry, n = mesh.count;
  const pos = g.attributes.position, nor = g.attributes.normal, uv = g.attributes.uv;
  const vc = pos.count, idx = g.index;
  const ic = idx ? idx.count : vc;
  const outPos = new Float32Array(n * vc * 3), outNor = new Float32Array(n * vc * 3);
  const outUv = uv ? new Float32Array(n * vc * 2) : null;
  const outCol = mesh.instanceColor ? new Float32Array(n * vc * 3) : null;
  const OutIdx = n * vc > 65535 ? Uint32Array : Uint16Array;
  const outIdx = new OutIdx(n * ic);
  const off = g.attributes.uvOff;
  const m = new THREE.Matrix4();
  for (let k = 0; k < n; k++) {
    mesh.getMatrixAt(k, m);
    _nm.getNormalMatrix(m);
    for (let i = 0; i < vc; i++) {
      _p.fromBufferAttribute(pos, i).applyMatrix4(m);
      _n.fromBufferAttribute(nor, i).applyMatrix3(_nm).normalize();
      const o = (k * vc + i) * 3;
      outPos[o] = _p.x; outPos[o + 1] = _p.y; outPos[o + 2] = _p.z;
      outNor[o] = _n.x; outNor[o + 1] = _n.y; outNor[o + 2] = _n.z;
      if (outUv) {
        let u = uv.getX(i), v = uv.getY(i);
        if (off) { u = u * 0.25 + off.getX(k); v = v * 0.25 + off.getY(k); }
        outUv[(k * vc + i) * 2] = u; outUv[(k * vc + i) * 2 + 1] = v;
      }
      if (outCol) { outCol[o] = mesh.instanceColor.getX(k); outCol[o + 1] = mesh.instanceColor.getY(k); outCol[o + 2] = mesh.instanceColor.getZ(k); }
    }
    for (let i = 0; i < ic; i++) outIdx[k * ic + i] = (idx ? idx.getX(i) : i) + k * vc;
  }
  const out = new THREE.BufferGeometry();
  out.setAttribute('position', new THREE.BufferAttribute(outPos, 3));
  out.setAttribute('normal', new THREE.BufferAttribute(outNor, 3));
  if (outUv) out.setAttribute('uv', new THREE.BufferAttribute(outUv, 2));
  if (outCol) out.setAttribute('color', new THREE.BufferAttribute(outCol, 3));
  out.setIndex(new THREE.BufferAttribute(outIdx, 1));
  return out;
}

/** Keep only the groups whose material is visible. */
function dropInvisible(mesh) {
  const mats = mesh.material, g = mesh.geometry;
  const keep = mats.map((m) => m.visible !== false);
  if (keep.every(Boolean)) return;
  const src = g.index, ids = [], groups = [], newMats = [];
  for (const grp of g.groups) {
    if (!keep[grp.materialIndex]) continue;
    const start = ids.length;
    for (let i = grp.start; i < grp.start + grp.count; i++) ids.push(src ? src.getX(i) : i);
    groups.push({ start, count: ids.length - start, materialIndex: newMats.length });
    newMats.push(mats[grp.materialIndex]);
  }
  const ng = g.clone();
  ng.setIndex(ids); ng.clearGroups();
  for (const gr of groups) ng.addGroup(gr.start, gr.count, gr.materialIndex);
  mesh.geometry = ng;
  mesh.material = newMats.length === 1 ? newMats[0] : newMats;
}

const normalCache = new Map();
/** Height (red channel of the bump texture) to a normal map. */
function bumpToNormal(tex, scale) {
  const key = tex.uuid + ':' + scale;
  if (normalCache.has(key)) return normalCache.get(key);
  const img = tex.image, w = img.width, h = img.height;
  const c = document.createElement('canvas'); c.width = w; c.height = h;
  const cx = c.getContext('2d', { willReadFrequently: true }); cx.drawImage(img, 0, 0);
  const src = cx.getImageData(0, 0, w, h).data, dst = cx.createImageData(w, h);
  const H = (x, y) => src[(Math.min(h - 1, Math.max(0, y)) * w + Math.min(w - 1, Math.max(0, x))) * 4] / 255;
  // slope scale: bumpScale is in three's units (height * scale per texel-ish); keep the same relative strength
  const k = scale * 2.0;
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const dx = (H(x + 1, y) - H(x - 1, y)) * k, dy = (H(x, y + 1) - H(x, y - 1)) * k; // v flipped by canvas row order
    const l = Math.hypot(dx, dy, 1), o = (y * w + x) * 4;
    dst.data[o] = (-dx / l * 0.5 + 0.5) * 255; dst.data[o + 1] = (dy / l * 0.5 + 0.5) * 255; dst.data[o + 2] = (1 / l * 0.5 + 0.5) * 255; dst.data[o + 3] = 255;
  }
  cx.putImageData(dst, 0, 0);
  const nt = new THREE.CanvasTexture(c);
  nt.colorSpace = THREE.NoColorSpace; nt.wrapS = tex.wrapS; nt.wrapT = tex.wrapT; nt.flipY = tex.flipY;
  normalCache.set(key, nt);
  return nt;
}

function fixMaterial(m, instancedColors) {
  const out = m.clone();
  if (instancedColors) out.vertexColors = true;
  if (out.bumpMap && !out.normalMap) {
    out.normalMap = bumpToNormal(out.bumpMap, out.bumpScale || 1);
    out.normalScale = new THREE.Vector2(1, 1);
  }
  out.bumpMap = null; out.aoMap = null;
  out.envMapIntensity = 1;
  return out;
}

export function flatten(root) {
  const meshes = [];
  root.traverse((o) => { if (o.isMesh) meshes.push(o); });
  const cache = new Map();
  const mapMat = (m, ic) => { const k = m.uuid + ic; if (!cache.has(k)) cache.set(k, fixMaterial(m, ic)); return cache.get(k); };
  for (const o of meshes) {
    if (Array.isArray(o.material)) dropInvisible(o);
    if (o.material.visible === false) { o.visible = false; continue; }
    const ic = !!o.isInstancedMesh && !!o.instanceColor;
    if (o.isInstancedMesh) {
      const flat = new THREE.Mesh(expandInstanced(o), null);
      flat.position.copy(o.position); flat.quaternion.copy(o.quaternion); flat.scale.copy(o.scale);
      flat.material = mapMat(o.material, ic);
      o.parent.add(flat); o.parent.remove(o);
      flat.updateMatrix();
    } else {
      o.material = Array.isArray(o.material) ? o.material.map((m) => mapMat(m, false)) : mapMat(o.material, false);
    }
  }
}
