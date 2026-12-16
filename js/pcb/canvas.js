/*
 * A 2D drawing surface for the procedural textures. On the page it is a <canvas>; inside the
 * Web Worker that runs the 3D engine (no DOM there) it is an OffscreenCanvas. Both upload to WebGL.
 */
export function makeCanvas(w, h) {
  const width = Math.max(1, Math.round(w)), height = Math.max(1, Math.round(h));
  if (typeof document !== 'undefined') {
    const c = document.createElement('canvas');
    c.width = width; c.height = height;
    return c;
  }
  return new OffscreenCanvas(width, height);
}
