/*
 * Renderer, camera and studio lighting for the floating board.
 * Transparent canvas: the page's flat section colours show through. The canvas may be an
 * OffscreenCanvas inside a Web Worker (see engine.js), so nothing here touches the DOM.
 */
import * as THREE from '../vendor/three/three.module.min.js';
import { RoomEnvironment } from '../vendor/three/addons/RoomEnvironment.js?v=3';

export const CAMERA_DISTANCE = 1000;
export const FOV = 24;
/**
 * The viewer's distance from the page, in CSS px. With the field of view fixed at FOV it grows
 * with the viewport's height, so perspective is a touch stronger in short windows.
 */
export const naturalViewPx = (vh) => vh / (2 * Math.tan((FOV * Math.PI) / 360));
/**
 * The camera the hero still is rendered with (?pcbposter, tools/render-hero-still.py), measured in
 * widths of the hero's fitted box (F): the viewer `distance` from the page, and where the camera's
 * axis meets the page, `x` / `y` left of / above the box's centre. Being relative to the box, the
 * view is the same at any size, so the live scene can use it while it takes over from the still
 * (they match in any window, on any device) before easing to the window's own camera (engine.js).
 * Close to a typical desktop's own camera, so that ease is slight. Re-render the still if changed.
 */
export const STILL_CAMERA = { distance: 3.1, x: 0.52, y: 0.03 };

export function createStage(canvas, { dpr }) {
  // 'default', not 'high-performance': asking for the fast GPU makes dual-GPU laptops switch
  // graphics cards, which can hitch the whole screen. The integrated GPU draws this at 60 fps.
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: 'default' });
  renderer.setClearColor(0x000000, 0);
  renderer.setPixelRatio(dpr);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.toneMapping = THREE.NeutralToneMapping;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFShadowMap;

  const scene = new THREE.Scene();
  scene.environmentIntensity = 0.55;

  const camera = new THREE.PerspectiveCamera(FOV, 1, 20, 6000);
  let viewW = 1440, viewH = 900, viewPx = naturalViewPx(viewH);
  const axis = { x: NaN, y: NaN }; // where the camera's axis meets the viewport (CSS px); NaN: centre
  // The camera sits CAMERA_DISTANCE world units from the page plane; its field of view makes that
  // distance look like viewPx CSS px, and a view offset moves its axis off the viewport's centre.
  const aim = () => {
    camera.fov = (2 * Math.atan(viewH / 2 / viewPx) * 180) / Math.PI;
    const ax = Number.isFinite(axis.x) ? axis.x : viewW / 2, ay = Number.isFinite(axis.y) ? axis.y : viewH / 2;
    if (Math.abs(ax - viewW / 2) < 0.01 && Math.abs(ay - viewH / 2) < 0.01) camera.clearViewOffset();
    else camera.setViewOffset(viewW, viewH, viewW / 2 - ax, viewH / 2 - ay, viewW, viewH);
    camera.updateProjectionMatrix();
  };
  camera.position.set(0, 0, CAMERA_DISTANCE);
  camera.lookAt(0, 0, 0);

  // Warm key light from upper-left-front (casts the component shadows), cool rim from behind.
  const key = new THREE.DirectionalLight(0xfff3e4, 3.2);
  key.castShadow = true;
  key.shadow.mapSize.set(2048, 2048);
  key.shadow.radius = 3;
  key.shadow.bias = -0.0004;
  const rim = new THREE.DirectionalLight(0xe4ecff, 1.6);
  const fill = new THREE.HemisphereLight(0xf3f6ff, 0x1a1c20, 0.12);
  scene.add(key, key.target, rim, rim.target, fill);

  const KEY_DIR = new THREE.Vector3(-0.55, 0.95, 0.75).normalize();
  const RIM_DIR = new THREE.Vector3(0.45, 0.55, -0.9).normalize();

  return {
    renderer, scene, camera, key, rim,
    /**
     * Studio reflections (the room environment). The room's shaders compile first, in the
     * background where the driver can, then the environment is baked.
     */
    async addEnvironment(parallel) {
      const room = new RoomEnvironment();
      const cam = new THREE.PerspectiveCamera(90, 1, 0.1, 100);
      if (parallel) await renderer.compileAsync(room, cam);
      else renderer.compile(room, cam);
      await new Promise((r) => setTimeout(r, 0));
      const pmrem = new THREE.PMREMGenerator(renderer);
      scene.environment = pmrem.fromScene(room, 0.03).texture;
      room.dispose?.();
      pmrem.dispose();
    },
    /** World units per CSS pixel on the z = 0 plane. */
    unitsPerPx() {
      return CAMERA_DISTANCE / viewPx;
    },
    /** The viewer's distance from the page (CSS px; see naturalViewPx) and where the camera's axis
     *  meets the viewport (CSS px; leave out for the centre). */
    setView(px, ax = NaN, ay = NaN) {
      viewPx = px; axis.x = ax; axis.y = ay;
      aim();
    },
    /** Where the world origin lands on screen (CSS px): the camera's axis. */
    axis() {
      return { x: Number.isFinite(axis.x) ? axis.x : viewW / 2, y: Number.isFinite(axis.y) ? axis.y : viewH / 2 };
    },
    resize(w, h) {
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      viewW = w; viewH = h;
      aim();
    },
    /** Keep the lights (and the shadow frustum) wrapped around the board. */
    aimLights(center, radius) {
      key.target.position.copy(center);
      key.position.copy(center).addScaledVector(KEY_DIR, radius * 4);
      const cam = key.shadow.camera;
      cam.left = -radius; cam.right = radius; cam.top = radius; cam.bottom = -radius;
      cam.near = radius * 0.5; cam.far = radius * 8;
      cam.updateProjectionMatrix();
      key.shadow.normalBias = radius * 0.0009;
      rim.target.position.copy(center);
      rim.position.copy(center).addScaledVector(RIM_DIR, radius * 4);
    },
  };
}
