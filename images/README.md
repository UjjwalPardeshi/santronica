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
| `og-card.jpg` | Branded 1200×630 share card: wordmark, hero headline and the hero render (not stock) | Re-make it if the headline or hero image changes | Link previews (WhatsApp/LinkedIn/etc.), og:image and twitter:image |
| `objects/*.webp` | Path-traced renders of the site's own 3D models, one per slot (hero line-up, FPGA chip, exploded and whole board, laptop and phone, field device), each at a few widths for `srcset` | Not photos — keep them. They are rendered from the models in `js/pcb` (not deployed): after changing a model, `js/pcb/cast.js` or the renderer, serve the repo and run `python3 tools/render-images/render.py` (about 75 minutes on an integrated GPU; `--preview hero` shows the line-up in seconds and checks nothing overlaps). It rewrites each slot's `<img>` in index.html and bumps its `?v=`. The GitHub check (`render.py --check`) fails until you do | The hero and the section headings' object slots |

## Replacement tips

- Keep roughly the same aspect ratio: 3:2 (1200×800) for cards, 1200×630 for `og-card.jpg`.
- JPG for photos, under ~300 KB each (compress at https://squoosh.app).
- Avoid client-confidential silkscreen text or schematics in shots.
- Neutral backgrounds (black, white or light grey) match the site's black/white bands best.

## Still worth adding later

- Team photo — builds trust on a services site
- Certification marks you support (CE, UL, FDA, IECEx/ATEX) if usage rights allow
- Client logos for a "Trusted by" strip (with written permission)
