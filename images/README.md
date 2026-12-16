# Images for the Santronica website

The site currently uses **royalty-free Unsplash photos** (Unsplash License — free for
commercial use, no attribution required). They are professional placeholders; replace
them with photos of YOUR actual products whenever you have them — same filename, drop
it in this folder, done. No code changes needed.

## Images currently in use

| File | Shows (stock) | Replace with (yours) | Used in |
|---|---|---|---|
| `pcb-prototype.jpg` | Dark PCB macro | Your best assembled PCB, close-up | "What We Build" card 1 |
| `connected-device.jpg` | Smart lock + mobile app | Your IoT device next to its app/dashboard | "What We Build" card 2 |
| `hazardous-plant.jpg` | Process/refinery plant | Your Zone 0/1 product or encapsulated board | "What We Build" card 3 |
| `lab-testing.jpg` | Engineer at test bench | Your lab/workbench (scope, soldering station) | "Why Us" section, large photo |
| `electronics-assembly.jpg` | Hands assembling a power board | Your team assembling/testing a board | "Why Us" section, small overlay photo |
| `og-preview.jpg` | PCB macro, 1200×630 | A branded 1200×630 social-share card | Link previews (WhatsApp/LinkedIn/etc.) |
| `hero-suite.webp` | Render of the site's own 3D hero line-up (field device, board, FPGA, laptop, phone) | Not a photo — keep it. Re-render it with `tools/render-hero-still.py` if a 3D model, the hero composite (js/pcb/cast.js), the hero pose or the hero layout changes, and bump its `?v=` in index.html | Hero, until the live 3D scene appears, and as the hero image when 3D is off |

## Replacement tips

- Keep roughly the same aspect ratio: 3:2 (1200×800) for cards, 1200×630 for `og-preview.jpg`.
- JPG for photos, under ~300 KB each (compress at https://squoosh.app).
- Avoid client-confidential silkscreen text or schematics in shots.
- Neutral backgrounds (black, white or light grey) match the site's black/white bands best.

## Still worth adding later

- Team photo (5 members) — builds trust on a services site
- Certification marks you support (CE, UL, FDA, IECEx/ATEX) if usage rights allow
- Client logos for a "Trusted by" strip (with written permission)
