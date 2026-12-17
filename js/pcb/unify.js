/*
 * Fewer shader programs, same pixels. three.js compiles one GPU program for every distinct material
 * set-up, and on a typical laptop GPU each one costs ~100 ms or more before the 3D can appear.
 * Many of the models' materials differ only in which texture slots they fill, so:
 *   - an empty colour, emissive, roughness, metalness or occlusion slot gets a 1x1 white texture:
 *     the first four multiply by exactly 1 and the occlusion map occludes nothing;
 *   - a physical material without clearcoat gets one too faint to show (it moves a pixel by well
 *     under a thousandth of one 8-bit step);
 *   - an instanced mesh without per-instance colours gets white ones (colour x 1).
 * Nothing on screen changes (checked pixel for pixel against the models without this pass), and
 * 26 programs become 13. Materials with their own shader code (onBeforeCompile) are left alone.
 * Not done: turning standard materials into physical ones would save two more programs, but it
 * shifts a few hundred pixels of highlight, so it is not "the same pixels".
 */
import * as THREE from '../vendor/three/three.module.min.js';

const SLOTS = ['map', 'emissiveMap', 'roughnessMap', 'metalnessMap', 'aoMap'];
const FAINT_CLEARCOAT = 1e-4;
const defaultOnBeforeCompile = THREE.Material.prototype.onBeforeCompile;

let white = null;
function whiteTexture() {
  if (!white) {
    white = new THREE.DataTexture(new Uint8Array([255, 255, 255, 255]), 1, 1);
    white.needsUpdate = true;
  }
  return white;
}

const own = (m) => m.isMeshStandardMaterial && m.onBeforeCompile === defaultOnBeforeCompile;

/** Make the materials (and instanced meshes) under `groups` share as few programs as possible. */
export function unifyMaterials(groups) {
  const done = new Set();
  for (const group of groups) {
    group.traverse((o) => {
      if (!o.isMesh) return;
      if (o.isInstancedMesh && !o.instanceColor) {
        o.instanceColor = new THREE.InstancedBufferAttribute(new Float32Array(o.instanceMatrix.count * 3).fill(1), 3);
      }
      for (const m of [].concat(o.material)) {
        if (done.has(m) || !own(m)) continue;
        done.add(m);
        for (const slot of SLOTS) if (!m[slot]) m[slot] = whiteTexture();
        if (m.isMeshPhysicalMaterial && !(m.clearcoat > 0)) m.clearcoat = FAINT_CLEARCOAT;
        m.needsUpdate = true;
      }
    });
  }
}
