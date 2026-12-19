# Handoff — Complex MD scaffold

_Last updated: 2026-12-18 (Asia/Hong_Kong)._

## Current state

A runnable local dashboard exists in `/mnt/data/wee/prot_cplx_gui`. It implements the first coarse-grained slice:

1. Upload or use the bundled 1AFO model; clean it, discover chains, and suggest membrane-embedded chains.
2. Queue one Martini 3 / GROMACS validation run (POPC, water, NaCl; 20 fs; NVT + NPT equilibration with backbone
   restraints; production; CPU energy rerun).
3. Watch six stages in the browser, cancel/retry, and inspect stage logs.
4. Read interface stability, per-chain-pair interaction energy, candidate key residues and a contact map.

The worker executes one queued run at a time. `workspace/` is the live state; `.venv/` is the working environment.

## How to run it

```bash
cd /mnt/data/wee/prot_cplx_gui
.venv/bin/python -m prot_cplx                      # http://127.0.0.1:5010
# transient user service:
systemd-run --user --unit=prot-cplx-dashboard \
  --description='Complex MD dashboard' \
  --working-directory="$PWD" \
  "$PWD/.venv/bin/python" -m prot_cplx
```

Check tools at <http://127.0.0.1:5010/api/readiness> or on the New run / Methods pages. To restart after Python
changes, `systemctl --user stop prot-cplx-dashboard` and run the `systemd-run` command again. Templates and static
files are read per request.

## What was verified

- `.venv/bin/python -m pytest -q` — **38 passed** (structure intake, settings, MDP generation, orientation, energy
  parsing, synthetic trajectory contacts/retention/hotspots, and the HTTP create/list/detail/cancel/retry/logs/download
  lifecycle). No test runs MD.
- `/mnt/data/wee/detergent-md-gui/.venv/bin/ruff check src tests` — clean (F, E9, I).
- Real end-to-end smoke run on 1AFO (0.02 ns equilibration, 0.1 ns production, auto GPU selection, auto-orientation):
  all six stages completed in **26.7 s**. Production had no LINCS warning. The analysis reported **21 starting
  interface contacts**, mean retention **0.9264**, interaction energy **−179.1 ± 6.1 kJ/mol** (Coul +2.4, LJ
  −181.5), and 21 candidate hotspot residues. No `step*.pdb` or
  `*_offsets.npz` files were left in the run tree. (The smoke run used a temporary workspace; the live workspace gets its own demo run.)
- Playwright (system Chrome) verified the Runs, New run, Run view and Methods pages: the example inspection shows two
  chains and enables Create; the completed run view renders four summary cards, two SVG charts, a contact map and the
  residue table. A browser-driven upload and Create flow (temporary no-worker server) redirected to the new queued run,
  disabled Create when no membrane chain was ticked, and showed the pending-stage log message without a failed request.
  The first screenshots exposed UI problems that were fixed: `[hidden]` was overridden by button CSS, the New run page
  did not update the connection indicator, and a queued run requested a not-yet-written stage log (now checked before
  fetching).
- The old-web lab-page theme (Draft 1) was verified in Chrome at 1400 px and 390 px after the restyle: Runs, New run
  (including example inspection), Run view and Methods render with no console errors; the document has no page-level
  horizontal overflow at 390 px; run-view controls (hotspot filter, pair select, log stage selector) still work; the
  contact map now uses a blue heat ramp with red native-contact outlines. `pytest` and `ruff` pass after the change.
- The tested tool recipe is independently recorded in `docs/research/cg-pipeline-recipe.md` (built by the md-scout
  teammate in `/tmp/cg-scout`): 1AFO in a 9×9×10 nm POPC box, 7302 atoms, martinize2 0.15.0, insane 1.2.0, GROMACS
  2026.3, energy labels `Coul-SR:Protein_A-Protein_B` / `LJ-SR:Protein_A-Protein_B`.
- Literature/methods research is in `docs/research/literature-methods.md` and `docs/research/tool-survey.md`. Key
  correction from that review: several items in the original list are all-atom or experimental rather than CG; only
  Kalli 2011/2013, Jeřábek 2016, Gomes 2025 and Chan 2025 are directly CG/multiscale. The PDF supplied at the parent
  directory (`S0959440X25000156`) is a protein-language-model review, not a CG-MD methods paper, so it is not used as
  evidence.

## Deliberate limits in this slice

- One trajectory per run; no automated replicas, no reference-structure comparison, no iRMSD/ΔSASA/association flag.
- Only POPC; no PIP₂/cholesterol/cardiolipin/asymmetric leaflets; no second composition.
- CG only; no backmapping or atomistic refinement.
- Candidate hotspots are contact-based only; not energetic decomposition and not validated functional hotspots.
- Auto-orientation is a PCA heuristic on the selected membrane chains and was tested on 1AFO only. It can fail for a
  complex with a large soluble domain; the reader must inspect the placement.
- Energy rerun is CPU-only because GROMACS refuses energy groups with GPU nonbonded. On large trajectories this will be
  the slow stage.
- A stage interrupted by a process restart restarts from its beginning; completed earlier stages are reused. GROMACS
  checkpoints are not used for auto-resume.
- No concurrent-run scheduling. Auto GPU choice uses the most free memory at run start and does not coordinate with the
  detergent dashboard or other GPU users.
- No delete-run UI. Remove a run only deliberately (or add a delete control with tests).
- `nvidia-smi` GPU indices are used directly with `-gpu_id`.

## Known implementation pitfalls (read before changing)

- `martinize2` writes its `molecule_*.itp` beside its working directory, not beside the topology path; the stage runs
  it with `cwd=cg`. It also emits `#include "martini.itp"`, which upstream M3 does not ship; the generated wrapper is
  mandatory. The wrapper order is `martini_v3.0.0.itp` → `ffbonded_v2` → phospholipid PC → solvents → ions.
- Do not use `insane -orient`; it did not upright the 1AFO dimer. Use `orient_cg_structure` (PCA on the selected
  chains' BB beads) and `insane -center -pbc rectangular`. Insane's `-p` output overwrites the topology with a
  `Protein 1` molecule and writes `NA+`/`CL-`; the pipeline normalises the GRO and rebuilds the topology.
- NVT/NPT with position restraints need `-r md/min.gro`; NPT needs `refcoord_scaling = com`. Do not add
  `nstpcouple = 20` with `tau_p = 4.0` on GROMACS 2026.
- `index.ndx` must be built from atom counts, not residue selections (the GRO file has no chain IDs and chains reuse
  residue numbers 1..N).
- Energy groups cannot use GPU nonbonded; the stage uses `-nb cpu` rerun. The `gmx energy` call selects terms by name.
- MDAnalysis writes `.<name>_offsets.npz` beside a trajectory; analysis opens the XTC through a temp symlink to keep the
  run tree immutable.
- Minimisation with Martini 3 constraints prints transient LINCS warnings and writes `step52b/c.pdb`; those debug files
  are removed after the stage. Production LINCS warnings fail the run.
- `Path(sys.executable).parent`, not `.resolve().parent`, to find the venv's `martinize2`/`insane` scripts.
- The browser has no JS build. `[hidden]` must beat button `display` rules; a global `[hidden]` rule is present.
- Pyproject uses `filterwarnings` with an escaped `\^` in a basic TOML string.

## Design exploration (2026-12-18)

- The original UI (cream paper, serif headings, green accent) was close in feel to the newer Detergent MD panel
  direction. The first set of alternatives, **Bilayer / Interface / Blueprint**, was judged too performative
  and corporate and was not adopted. It is kept for the record at
  `docs/design/2026-12-18-visual-directions.html` and `docs/design/2026-12-18-visual-directions.md`.
- A second set of three old-web drafts from roughly 1999–2003 is on a static board at
  `docs/design/2026-12-18-old-web-drafts.html` (screenshot
  `docs/design/screenshots/2026-12-18-old-web-drafts.png`, notes
  `docs/design/2026-12-18-old-web-drafts.md`):
  - **Draft 1 — lab homepage, c. 2001:** Times New Roman, blue underlined links, gray tables, left nav.
  - **Draft 2 — lab intranet, c. 2003:** beveled gray controls, Verdana, navy title bar, tabs, status LEDs.
  - **Draft 3 — GeoCities homepage, c. 1999:** starfield, pixel dimer, visitor counter, 88×31 badges, Comic Neue.
- **Draft 1 was chosen and is now implemented as the dashboard theme.** The live UI uses the old-web lab-page
  typography and palette: Times New Roman body, blue underlined links, gray table headers and 1px table borders,
  a pixel bilayer mark in the header/favicon, beveled gray buttons and fields, a yellow caveat strip, green completed
  stages, a white monospace log box, and a blue contact-map heat ramp. `app.css` was rewritten; `base.html` gained the
  brand icon and lab-page header; `app.js` contact-map cells now use CSS variables. The mock's left sidebar and dead
  lookup form were deliberately not copied; the existing working top navigation, forms and results layout stay.
- The other two drafts and the first (rejected) design set remain for the record. The mock boards use real 1AFO
  smoke-run numbers but are static; Draft 3's board loads Comic Neue and VT323 from Google Fonts.

## Suggested next work

1. Test a real predicted **soluble–membrane** complex with a larger soluble partner and verify the membrane placement,
   box and orientation. Test a ≥3-chain complex and the multi-pair energy groups end to end.
2. Add ≥3 independent replicas and report per-replicate values + spread; add a duplicate/replicate action.
3. Add a second membrane composition and a control composition; expose lipid selection with validated ITP includes.
4. Add association flag, interface RMSD, ΔSASA and an optional reference comparison; show them before adding any
   stronger verdict language.
5. Add CG→AA backmapping (CG2AT2) and an atomistic refinement stage with a proper membrane; then MM/PBSA or per-residue
   energy decomposition. The research notes list the caveats.
6. Add run deletion and a compare view.

## Live demo

The service is running at <http://127.0.0.1:5010> (transient user unit `prot-cplx-dashboard`, workspace
`/mnt/data/wee/prot_cplx_gui/workspace`). One short demo run exists:

- `634e29c0c1e4` — “Example — glycophorin A (0.1 ns smoke)”, 0.02 ns equilibration + 0.1 ns production, 11
  production frames, 21 predicted interface contacts, mean retention 0.9177, interaction energy −158.19 ± 6.667 kJ/mol
  (LJ −162.9, Coulomb +4.7), 21 candidate hotspot residues, no LINCS warning in production. URL:
  <http://127.0.0.1:5010/runs/634e29c0c1e4>.
- The screenshot-verification pass also left two draft uploads under `workspace/drafts/`; drafts are not runs and are
  not listed.
- A 100 ns production run of a 1AFO-sized system should take roughly 17 minutes at the tested GPU speed, excluding
  equilibration and the CPU energy rerun; this has not been timed end to end.
- Final screenshots are in `docs/screenshots/` (`runs.png`, `new-run.png`, `run-view.png`, `run-view-full.png`).
