/*
 * Composite scenes: several models shown together in one slot. Model-space millimetres,
 * y up, the camera looks down -z at pose rx = 0 (see ensemble.js for `anchor` / `at`).
 * `rotation` [x, y, z] tilts about x first, then turns about the vertical.
 * The software stays at real size; the board and the FPGA are enlarged (1.7x, 2x) so the
 * hardware reads at hero size next to a 30 cm laptop.
 */
export const COMPOSITES = {
  // Hero: the whole studio at a glance, standing on one surface. Hardware at the sides and front (the
  // field device for industrial / intrinsic safety, the board, the FPGA), software at the back (the
  // laptop with a web app, the phone with a mobile app on its stand). From the hero's view (rx 22,
  // spin -10) no part covers another: tools/render-images/render.py --preview hero checks it.
  suite: [
    { model: 'laptop', anchor: [0.5, 0, 0.5], at: [0, 0, 0] },
    { model: 'phone', rotation: [76, -26, 0], anchor: [0.5, 0, 0.5], at: [218, 0, 50], stand: true },
    { model: 'device', rotation: [90, 28, 0], anchor: [0.5, 0, 0.5], at: [-246, 0, 30] },
    { model: 'pcb', rotation: [0, 16, 0], scale: 1.7, anchor: [0.5, 0, 0.5], at: [-100, 0, 252] },
    { model: 'chip', rotation: [0, -22, 0], scale: 2, anchor: [0.5, 0, 0.5], at: [136, 0, 226] },
  ],
  // Software section: the laptop (web apps) with a phone (mobile apps) leaning beside it.
  duo: [
    { model: 'laptop', anchor: [0.5, 0, 0.5], at: [0, 0, 0] },
    { model: 'phone', rotation: [76, -26, 0], anchor: [0.5, 0, 0.5], at: [236, 0, 55], stand: true },
  ],
};
