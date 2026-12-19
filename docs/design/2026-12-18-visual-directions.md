# Visual directions — Complex MD

_18 December 2026. Design brainstorming, no app code changed._

> **Follow-up, same day:** these three directions were judged too performative and corporate and were not adopted.
> See the [old-web drafts](2026-12-18-old-web-drafts.md) for the next set. This page is kept for the record.

[Open the design board](2026-12-18-visual-directions.html) · [Board screenshot](screenshots/2026-12-18-visual-directions.png)

## Why change the current look

The running dashboard uses warm cream paper, an old-style serif display face and a dark-green accent. That
is a deliberate editorial "lab notebook" look, but it sits close to the newer **Detergent MD** panel drafts
(pale paper, Zilla Slab/Archivo, dark green progress) and still shares the older Detergent MD's cool-light
dashboard family. A complex dashboard should look like its own instrument.

The three directions below keep the same page content and honest labels. Each mock uses the real 1AFO
smoke-run numbers. They differ in palette, type and visual motif, not just color.

| | **A — Bilayer** | **B — Interface** (recommended) | **C — Blueprint** |
|---|---|---|---|
| Idea | Dark trajectory-viewer crossed with a readout strip | Two chains, one seam: the pair drives the system | A lab protocol printout |
| Background | Deep blue-black | Cool paper-white | Pale graph paper |
| Primary | Lime | Ink + violet accent | Ink + ultramarine |
| Chain A / B | Cyan / coral | Violet / coral | Blue / vermilion |
| Display | Space Grotesk | Sora | IBM Plex Sans Condensed |
| Body | Inter | IBM Plex Sans | IBM Plex Sans |
| Data | JetBrains Mono | IBM Plex Mono | IBM Plex Mono |
| Best at | Analysis sessions, trajectories | Light reports, run view, chain-pair reading | Dense queues, IDs, protocol sheets |
| Trade-off | Methods prose needs a light reading mode | Chain colors must stay semantic, never status | Can feel cold outside data-heavy pages |

## Recommendation: B, Interface

Make the subject of the dashboard — two chains and the interface between them — the visual system.

- **Chain color is identity, not decoration.** Chain A is violet, chain B is coral; the pair label
  `A–B` carries the letters as well as the colors, so meaning never rests on color alone. Violet and coral
  are never reused for success/warning.
- **A seam, not a ribbon.** A two-tone line under the run title and a pair tag with chain-colored ends
  repeatedly say "two chains meet here" without stock molecule art.
- **One verdict card, quieter numbers.** The first summary card is ink-dark and carries the overall result;
  the rest are quiet white cards. This matches how the page is read.
- **Measurements in mono.** Sora gives headings a clear modern voice, IBM Plex Sans carries plain-language
  copy, IBM Plex Mono makes numbers and units unmistakable.
- **Cool, not paper.** `#F5F7FC` paper and white surfaces are a clear break from cream/editorial, while
  staying comfortable for reading long results.

Borrow from the other two: the single readout strip and an optional dark analysis view from **Bilayer**;
numbered stages 01–06, mono labels and tighter tables from **Blueprint** (leave the graph-paper background
out of the default).

## Proposed tokens (if Interface is chosen)

| Role | Value |
|---|---|
| Paper / surface | `#F5F7FC` / `#FFFFFF` |
| Ink / soft | `#101A2B` / `#4E5B70` |
| Lines | `#DFE6F1` / `#BFCCDE` |
| Chain A | `#5B4BFF` |
| Chain B | `#FF6B45` |
| Interface / success | `#0E9F8A` |
| Membrane / sand | `#C8A76C` |
| Warning | `#C98A17` |
| Error | `#C53A2F` |
| Corner radius | 14 px cards, 6 px inputs |

Chain palette for >2 chains should be a fixed categorical sequence in chain order, checked for contrast
and color-vision deficiency. Do not derive chain color from a status palette. Status stays on ink, teal,
amber and red; pair IDs always include the chain letters.

Fonts are all SIL Open Font License: **Sora** (display, 600/700), **IBM Plex Sans** (body, 400/500/600) and
**IBM Plex Mono** (data, 400/500/600). The board loads them from Google Fonts for review; production should
self-host woff2 files alongside the app so the local dashboard works offline.

## Structural changes worth considering

These are where the design becomes more than a skin:

1. Show chain chips in the run header and pair labels, using the same color everywhere (new run selection,
   run view, tables). Persist by chain ID, not by row position.
2. Replace the green tint in the contact map with a theme-controlled heat ramp; keep the native-contact
   outline distinct (not only a color).
3. Use a single "readout strip" for the four summary numbers; give the overall verdict more visual weight
   than individual pair energies.
4. Add a small two-chain mark (two beads, one interface) as the brand/favicon instead of a general letterform.
5. Only after the light theme settles, consider a dark mode for long analysis sessions rather than making
   dark the default.

## Accessibility and honesty checks

- Body text and numbers need at least 4.5:1 contrast; large values at least 3:1. Check both themes.
- Pair/status meaning must survive without color: chain letters, retained/mixed/lost words, native-contact outline.
- Keep the existing plain-language labels and the "not binding measurements" note. A new look is not a
  reason to strengthen the scientific claims.
- Keep visible keyboard focus, reduced-motion support and the `[hidden]` behavior already in the CSS.

## Open decisions

- Pick a direction (the recommendation is **Interface**).
- Do chain colors persist by chain ID (A always violet) or get assigned per run by order? Persisting is easier
  to learn but requires a fixed mapping for unusual chain IDs.
- Light-first only, or invest in a dark mode for the Bilayer-style analysis view?
- How much layout change is allowed beyond CSS? The pair chips, readout strip and numbered stages need small
  markup changes.

## Files

- `docs/design/2026-12-18-visual-directions.html` — static board, not wired to the app.
- `docs/design/screenshots/2026-12-18-visual-directions.png` — board screenshot.
- Current styling lives in `src/prot_cplx/static/app.css`; the server-rendered shell is
  `src/prot_cplx/templates/base.html`.
