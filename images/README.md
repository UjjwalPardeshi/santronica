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
| `stills/*.webp` | Renders of the site's own 3D objects: one per 3D slot (hero line-up, chip, board, laptop and phone, field device), and for the slots that show on tablets and phones a `-medium` and a `-narrow` version seen as those windows see them | Not photos — keep them. After changing anything the 3D scene draws (a model, js/pcb/*, a slot's data-pcb-* attributes, the palette), serve the repo and run `python3 tools/render-stills.py`: it re-renders them, rewrites each slot's `<picture>` in index.html, and bumps a still's `?v=` only if it changed. The GitHub check (`render-stills.py --check`) fails until you do | Each 3D slot, until the live 3D scene appears; the hero's stays as the hero image when 3D is off |

## Replacement tips

- Keep roughly the same aspect ratio: 3:2 (1200×800) for cards, 1200×630 for `og-preview.jpg`.
- JPG for photos, under ~300 KB each (compress at https://squoosh.app).
- Avoid client-confidential silkscreen text or schematics in shots.
- Neutral backgrounds (black, white or light grey) match the site's black/white bands best.

## Still worth adding later

- Team photo (5 members) — builds trust on a services site
- Certification marks you support (CE, UL, FDA, IECEx/ATEX) if usage rights allow
- Client logos for a "Trusted by" strip (with written permission)
