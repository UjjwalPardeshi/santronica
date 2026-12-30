/*
 * How an object is turned for its image: q = Rz(rz) * Ry(ry) * Rx(rx) * Ry_local(spin), angles in
 * degrees. rx tips the object towards the camera (the camera looks down -z), so it is how far the
 * camera looks down onto the floor it stands on; spin turns it about its own vertical.
 */
import * as THREE from '../vendor/three/three.module.min.js';

const D2R = Math.PI / 180;
const Y_AXIS = new THREE.Vector3(0, 1, 0);
const _e = new THREE.Euler(), _q = new THREE.Quaternion();

export function poseQuaternion(p, out = new THREE.Quaternion()) {
  _e.set(p.rx * D2R, p.ry * D2R, p.rz * D2R, 'ZYX');
  out.setFromEuler(_e);
  _q.setFromAxisAngle(Y_AXIS, p.spin * D2R);
  return out.multiply(_q);
}
