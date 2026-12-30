/*
 * A 2D drawing surface for the procedural textures: a <canvas> where there is a DOM, else an
 * OffscreenCanvas (in a worker). Both upload to WebGL.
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
