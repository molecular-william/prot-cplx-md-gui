# Old-web drafts for Complex MD

_18 December 2026. Follow-up to [the first visual directions](2026-12-18-visual-directions.md)._

> **Chosen the same day: Draft 1, the 2001 lab homepage.** It is now implemented as the dashboard theme. The mock
> board and notes below are kept as the design record. The implementation follows the mock's typography, links,
> tables, logo and beveled controls, but keeps the existing working top navigation and forms instead of the mock's
> left sidebar and dead "look up a run" box. Current screenshots: `docs/screenshots/`.

[Open the draft board](2026-12-18-old-web-drafts.html) · [Board screenshot](screenshots/2026-12-18-old-web-drafts.png)

The first three directions were judged too performative and corporate. This set goes the other way: hand-made pages
from roughly 1999–2003. Each draft uses the real 1AFO smoke-run numbers and the same plain-language caveats.

## The three drafts

| | **Draft 1 — Lab homepage, c. 2001** | **Draft 2 — Lab intranet, c. 2003** | **Draft 3 — GeoCities homepage, c. 1999** |
|---|---|---|---|
| Mood | A university group page typed by hand | An internal database you log into with a shared group account | A personal homepage hosted on a free web service |
| Type | Times New Roman, Arial table labels, Courier New numbers | Verdana/Tahoma chrome, Courier New numbers | Comic Neue headings, Verdana body, VT323 counter |
| Colors | White, black, link blue `#0000EE`, gray table borders, `#000080` headings | Windows gray `#D4D0C8`, navy `#003366`, gradient blue title bar | Black/navy starfield, cyan, magenta, yellow |
| Cues | Blue underlined links, left nav column, gray table headers, last-updated footer | Beveled buttons, tabs, sunken search box, blue panel headers, green status LEDs | Tiled stars, beveled frame, pixel dimer, visitor counter, 88×31 badges, guestbook links |
| Strengths | Credible, calm, dense; reads like a paper or database record | Good for queues, tools and tables; structure without marketing | Personality; makes the tool feel like a place |
| Risks | Plain can look unfinished; 11–12 px text is too small on a modern screen | Bevels multiply; easy to look like a retro skin rather than a working tool | Neon on black is tiring; jokes can crowd the results |

## Which one I would try

- **For daily work: Draft 1.** It drops the visual branding and lets the table, chart and labels do the job. It is
  also the easiest to keep readable: bigger body text and table text would not break the look.
- **Draft 2** if the run list grows into a queue with many entries and status lights; it is the most obviously
  "dashboard" of the three.
- **Draft 3** is the wildcard. It would make a memorable runs page or a homepage, but I would not use a starfield
  behind the Methods text. If it is picked, keep the 88×31 badges and counter optional and calm the tables down.

## Implementation notes (applied for Draft 1)

- No new design system or token vocabulary is needed. Mostly old font stacks, table borders, link styling and a few
  simple CSS rules.
- Keep real usability: body text around 14–16 px, real form labels, working links, no dead controls. The mock's
  visitor counter and guestbook would be either removed or clearly optional.
- Use real fonts or local fallbacks. Draft 1 and 2 use classic web-safe stacks. Draft 3 loads Comic Neue and VT323
  from Google Fonts for the board; a real implementation should self-host them if used.
- Still keep the disclaimers: a retained contact is a stability signal, the energy is not a binding free energy, and
  the 0.1 ns run is a smoke check.
- Test all pages at a normal desktop width; these eras did not worry about responsive layout.

## Files

- `docs/design/2026-12-18-old-web-drafts.html` — static board, not wired to the app.
- `docs/design/screenshots/2026-12-18-old-web-drafts.png` — board screenshot.
- The previous, rejected directions remain at `docs/design/2026-12-18-visual-directions.md` for the record.

Draft 1 was chosen on 18 December 2026 and is implemented in `src/prot_cplx/static/app.css`,
`src/prot_cplx/templates/base.html`, and the themeable contact-map colours in `app.js`.
