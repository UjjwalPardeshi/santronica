/*
 * The page side of the choreography: reads the [data-pcb-slot] boxes into plain data, because the
 * 3D engine may run in a Web Worker, where there is no DOM. No three.js here, so the page never
 * has to load it. Slots with a 0x0 box (display:none at this breakpoint) are left out.
 */
const num = (el, name, dflt) => {
  const v = parseFloat(el.getAttribute(`data-pcb-${name}`));
  return Number.isFinite(v) ? v : dflt;
};
const clamp01 = (x) => Math.min(1, Math.max(0, x));

/** Every slot's centre and size (document px), the model it shows and its pose. */
export function readSlots() {
  const sx = window.scrollX, sy = window.scrollY;
  return [...document.querySelectorAll('[data-pcb-slot]')]
    .map((el) => {
      const r = el.getBoundingClientRect();
      if (r.width < 2 || r.height < 2) return null;
      return {
        name: el.getAttribute('data-pcb-slot'),
        model: el.getAttribute('data-pcb-model') || 'pcb',
        cx: r.left + sx + r.width / 2, cy: r.top + sy + r.height / 2, w: r.width, h: r.height,
        pose: {
          rx: num(el, 'rx', 60), spin: num(el, 'spin', 0), ry: num(el, 'ry', 0), rz: num(el, 'rz', 0),
          explode: clamp01(num(el, 'explode', 0)), fit: num(el, 'fit', 0.9), opacity: clamp01(num(el, 'opacity', 1)),
        },
      };
    })
    .filter(Boolean);
}

/** The model every slot asks for, hidden ones included (a resize can reveal them), in page order. */
export function slotModels() {
  return [...document.querySelectorAll('[data-pcb-slot]')].map((el) => el.getAttribute('data-pcb-model') || 'pcb');
}
