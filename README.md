# Complex MD

A local dashboard for **coarse-grained stability checks of predicted membrane-protein complexes** (for example
AlphaFold-Multimer or docking models). It takes a predicted complex, builds a Martini 3 system in a POPC bilayer, runs
a short GROMACS workflow, and reports:

- how many of the starting interface contacts are still present over time;
- the short-range interaction energy between each pair of protein chains;
- the residues that stay in contact most often, and their partner residues;
- a residue-level contact map for each chain pair.

It is deliberately honest about what one coarse-grained trajectory can say. It is a **model-stability report**, not a
binding measurement and not proof that a predicted pose is the native one. Read **Methods** in the dashboard or the
research notes in `docs/research/` before drawing conclusions.

## Screenshots

![Runs page](docs/screenshots/runs.png)

![Run view with interface stability, energies and key residues](docs/screenshots/run-view.png)

The run shown is the bundled 1AFO example with a deliberately short 0.1 ns production run (a smoke check of the
pipeline, not a scientific result). A screenshot of the full form is in `docs/screenshots/new-run.png`.

## Visual design

The dashboard uses Draft 1 of the old-web design set: a 2001-style lab homepage with Times New Roman,
blue underlined links, gray result tables, a pixel bilayer mark and classic beveled form controls. The
current page structure and working forms were kept. The design board, alternatives and rationale are in
[the old-web drafts](docs/design/2026-12-18-old-web-drafts.md).

## What the first scaffold does

- Accepts one PDB prediction (first `MODEL` used) with at least two protein chains; the 20 standard amino acids are
  supported. Waters, ions and ligands are ignored and listed in a warning.
- Lets the reader tick which chains should be embedded in the membrane.
- Builds Martini 3 chains with `martinize2` (DSSP via mdtraj; no external DSSP binary needed), an elastic network
  inside each chain, and backbone restraints for equilibration only.
- Auto-orients the selected membrane chains by aligning the long axis of their backbone beads to z (or keeps the
  input orientation), then embeds the whole complex in a POPC bilayer with `insane` (water, 0.15 M NaCl by default).
- Runs minimisation (CPU), 20% NVT + 80% NPT equilibration, production with GROMACS 2026.3 (GPU if selected), and a
  CPU energy rerun. The tested recipe is documented in `docs/research/cg-pipeline-recipe.md`.
- Analyses every production frame against the starting coarse-grained interface. Contact cutoff: 0.6 nm at CG
  resolution. The interface-stability labels are a documented heuristic: retained ≥ 0.5 mean contact retention,
  mixed 0.2–0.5, lost < 0.2.
- Shows per-chain-pair interaction energies (LJ + Coulomb short-range, mean ± SEM) from GROMACS energy groups. A
  negative value is attractive; it is **not** a binding free energy.
- Runs one coarse-grained trajectory per run, one run at a time.

## What it does not do yet

- No atomistic MD, CG→AA back-mapping, MM/PBSA/MM-GBSA or free-energy sampling. Phase 2 is outlined on the Methods
  page and in `docs/research/literature-methods.md`.
- Only a pure POPC membrane. Anionic/PIP₂ mixtures, cholesterol, asymmetric leaflets, nanodiscs and bilayer thickness
  scans are not exposed.
- No automated independent replicates. Create independent runs (different random seeds) before treating a result as
  reproducible.
- No experimental-reference comparison (DockQ/pDockQ) and no iRMSD/ΔSASA yet.
- No mpirun/multi-rank support. The tested GROMACS is an MPI + CUDA build; the dashboard runs one MPI rank and uses
  `-ntomp 4`, never `-ntmpi`.
- The service does not reserve GPUs against other tools. Auto picks the GPU with the most free memory at run start.

## Install

Requirements: Linux (the pipeline runs GROMACS and bash-free command sequences), Python 3.11+, and GROMACS 2026.x.
The tested host uses `/usr/local/gromacs/2026.3/bin/gmx`.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e ".[test]"
```

This installs Flask, numpy, scipy, MDAnalysis, mdtraj, vermouth and insane; the `martinize2` and `insane` console
scripts land in `.venv/bin`. The Martini 3 force-field ITPs are bundled under
`src/prot_cplx/forcefields/martini3/` (copied from the M3-Lipid-Parameters release; see its `LICENSE.txt`).

GROMACS is resolved automatically from `config/tools.json`, `PROT_CPLX_GROMACS`, `PATH`, or the common install paths.
If a path is declared in `config/tools.json`, it is used only if it is an executable; the dashboard does not silently
substitute another build. Copy `config/tools.example.json` to `config/tools.json` to pin tools:

```json
{
  "gromacs": "/usr/local/gromacs/2026.3/bin/gmx",
  "martinize2": ".venv/bin/martinize2",
  "insane": ".venv/bin/insane"
}
```

Relative paths in `config/tools.json` resolve from the repository root.

## Start

```bash
.venv/bin/python -m prot_cplx                 # http://127.0.0.1:5010
.venv/bin/python -m prot_cplx --no-worker     # inspect only; queued runs stay queued
```

Opening **New run** shows tool readiness. The first start creates `workspace/`. Useful environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `PROT_CPLX_WORKSPACE` | `<repo>/workspace` | Run and draft storage. |
| `PROT_CPLX_GROMACS` | auto-detected | Explicit GROMACS executable (same rule as a declared tool). |
| `PROT_CPLX_HOST` / `PROT_CPLX_PORT` | `127.0.0.1` / `5010` | Bind address. |
| `PROT_CPLX_WORKER` | `1` | Set to `0` to serve without executing queued runs. |

To keep it running as a transient user service:

```bash
systemd-run --user --unit=prot-cplx-dashboard \
  --description='Complex MD dashboard' \
  --working-directory="$PWD" \
  "$PWD/.venv/bin/python" -m prot_cplx
```

Then open <http://127.0.0.1:5010>. Restart after Python changes:

```bash
systemctl --user stop prot-cplx-dashboard
# run the systemd-run command again
```

`GET /api/readiness` and the **New run** / **Methods** panels report missing tools, force-field files, Python
packages and GPUs.

## Run storage

```
workspace/
  drafts/<draft-id>/complex.pdb, meta.json     inspected uploads
  runs/<run-id>/
    run.json                                   manifest, stage status, commands, settings, summary
    input/complex.pdb, meta.json               cleaned input and original-numbering map
    cg/                                        martinize2 output, wrapper, oriented CG structure
    system/                                    POPC system.gro, topol.top, index.ndx
    mdp/                                       min, nvt, npt, prod, rerun settings
    md/                                        GROMACS outputs
    analysis/summary.json, *.csv, interaction.xvg
    logs/<stage>.log                           exact commands and captured output
```

Every stage records its commands and exit codes in `run.json`; console output is in `logs/`. Downloads on the run page
expose `summary.json`, `interfaces.csv` and `hotspots.csv`. `run.json` and the analysis summary are the source of truth
for the browser; rerunning analysis on a trajectory does not modify the trajectory.

Run ids are 12 hex characters; draft ids are 16. Paths are validated before use. Uploaded structures are size-limited
and parsed before any tool sees them.

## Tests

```bash
.venv/bin/python -m pytest -q
.venv/bin/pytest -q                    # same suite
```

The suite covers structure intake/validation, settings, MDP generation, auto-orientation, energy-xvg parsing, the
synthetic trajectory contact/retention/hotspot analysis, and the HTTP run lifecycle (create, list, detail, cancel,
retry, logs, downloads). It does not run MD; the supplied smoke recipe is in
`docs/research/cg-pipeline-recipe.md`, and the dashboard itself was exercised end-to-end on 1AFO.

## A note on known log noise

Steepest-descent minimisation with Martini 3's backbone constraints can print transient `LINCS WARNING` lines. The
minimisation still converges in the tested system; the stage removes GROMACS' debug `step*.pdb` files afterwards. If
production MD reports a LINCS warning, the run stops and its trajectory is not analysed. The logs also contain harmless
`hwloc` / OpenMPI warning lines on this host.

The runtime and results are single-trajectory simulation evidence. Validate key contacts experimentally (mutagenesis,
FRET, cryo-EM, biochemical assays) before treating them as biological conclusions.

## Reading

- `docs/research/literature-methods.md` — operational definitions, metrics, limits, energy formula and 36 references.
- `docs/research/tool-survey.md` — tool survey and phase-1 recommendation.
- `docs/research/cg-pipeline-recipe.md` — tested commands, MDPs, topology repair and interaction-energy recipe.
- `docs/HANDOFF.md` — current state, verified checks and next steps.
- `AGENTS.md` — rules for agents working in this repository.

## Credits and third-party material

- **Martini 3** (Souza et al., *Nature Methods* 2021, doi:10.1038/s41592-021-01098-3) and the M3-Lipid-Parameters ITP
  set; the bundled files keep their Apache-2.0 licence in
  `src/prot_cplx/forcefields/martini3/LICENSE.txt`.
- **1AFO** (glycophorin A transmembrane dimer, NMR) from the RCSB PDB, used as the bundled example; see
  `src/prot_cplx/examples/README.md`.
- `martinize2` / vermouth, `insane`, GROMACS, MDAnalysis, mdtraj.

This is local research software; it has no separate public licence file yet.
