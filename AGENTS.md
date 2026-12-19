# Project guidance for coding agents

Rules, invariants and commands for this checkout. Current state and open items: `docs/HANDOFF.md`. Scientific
definitions and the tested recipe: `docs/research/`. Read `docs/HANDOFF.md` before the first edit and leave it current.

## Goal

One local Flask service that turns a predicted membrane-protein complex into a Martini 3 / GROMACS stability report:
one trajectory per run, six stages, interface contacts, pair interaction energies and key residues. The dashboard is
scientific scaffolding, not proof of binding.

## Where things are

- `src/prot_cplx/app.py` — Flask app factory, pages, `/api/*` routes, error mapping.
- `src/prot_cplx/structure.py` — PDB intake and cleaning, chain analysis, original-residue map, drafts.
- `src/prot_cplx/settings.py` — validated user settings, seed creation.
- `src/prot_cplx/store.py` — one JSON manifest per run and draft, atomic writes, cancellation/retry state, recovery.
- `src/prot_cplx/tools.py` — tool resolution and readiness. `config/tools.json` is optional; a declared path is
  verified or reported missing, never substituted. The venv's console scripts are found via `Path(sys.executable).parent`
  (do not `.resolve()` the interpreter symlink or you lose the venv bin directory).
- `src/prot_cplx/pipeline.py` — stage commands, MDP generation, CG orientation, topology/index repair, energy rerun.
  `docs/research/cg-pipeline-recipe.md` records the commands that were proved on 1AFO.
- `src/prot_cplx/analysis.py` — contact retention, residue rows, energy-xvg parsing, CSV/JSON outputs.
- `src/prot_cplx/worker.py` — the single background worker; runs queued jobs oldest first.
- `src/prot_cplx/templates/`, `src/prot_cplx/static/` — the browser surface; no JavaScript build step.
- `src/prot_cplx/forcefields/martini3/` — bundled M3 ITPs (read-only provenance).
- `src/prot_cplx/examples/glycophorin_A_dimer.pdb` — 1AFO model 1, original residue numbering 62–101.
- `tests/` — fast tests only; no MD runs.
- `workspace/` — mutable run state, gitignored. Never use it as test input.

## Run contract

Stages, in order: `parameterize`, `embed`, `minimize`, `equilibrate`, `production`, `analyse`.

- Run types: coarse-grained Martini 3 only. One POPC bilayer. No atomistic or backmapping stage exists in this slice.
- A run status ends `completed`, `failed`, `cancelled` (or remains `queued`). A stage ends `completed`, `failed`,
  `cancelled` or stays `pending`. `run.json` is the record; completed stages are kept on failure/cancel and reused by
  retry.
- The production stage refuses a trajectory whose GROMACS log contains `LINCS WARNING`. Minimisation may print
  transient LINCS warnings and removes `step*.pdb` debug files.
- `prepare` is split into `parameterize` and `embed`; `parameterize` writes `cg/molecule_*.itp` beside its working
  directory, so it runs with `cwd=cg`.
- `embed` pre-orients with PCA over the selected membrane chains' `BB` beads when orientation is `auto`; do not use
  `insane -orient`. It always uses `-center`, `-charge auto`, `-pbc rectangular`.
- `insane -p` overwrites its topology file with a `Protein 1` molecule and writes `NA+`/`CL-`; the pipeline normalises
  ion names in `system.gro` and rewrites the final topology from `molecule_*.itp` + insane's lipid/solvent/ion rows.
- The force-field wrapper must include, in this order: `martini_v3.0.0.itp`, `martini_v3.0.0_ffbonded_v2.itp`,
  `martini_v3.0.0_phospholipids_PC_v2.itp`, `martini_v3.0.0_solvents_v1.itp`, `martini_v3.0.0_ions_v1.itp`.
  martinize2's emitted `#include "martini.itp"` does not exist upstream.
- MDP protocol: 20 fs step, 5,000,000 steps per 100 ns; 20% NVT + 80% NPT equilibration with `-DPOSRES` and
  `-r md/min.gro`; `refcoord_scaling = com` in NPT; production and rerun have no `-DPOSRES`; `constraints = none`;
  Verlet, 1.1 nm cutoffs, reaction-field εr=15. Do **not** add `nstpcouple = 20` (GROMACS 2026 rejects it with
  `tau_p = 4.0`). The tested GROMACS is MPI + CUDA: one MPI rank, `-ntomp 4`, never `-ntmpi`.
- Energy groups are `Protein_<chain-id>`. GROMACS refuses `energygrps` with GPU nonbonded; the analysis stage runs
  `gmx mdrun -rerun ... -nb cpu`, then `gmx energy` selected by names (`Coul-SR:Protein_A-Protein_B`,
  `LJ-SR:Protein_A-Protein_B`). Direct selection by name is tested; the menu is not parsed.
- `index.ndx` groups come from atom counts, not residue selections: both chains use residue numbers 1..N and the GRO
  file has no chain IDs. Groups: `Protein_<id>`, `Protein`, `Membrane`, `Solvent`, `Rest`, `System`.
- A run currently executes one at a time. Do not start a second worker process against the same workspace.

## Invariants

- A stage records the exact command line(s), exit code and log path. No shell=True is used.
- `input/complex.pdb` is cleaned and immutable once a run exists. Original chain IDs and residue numbers live in
  `input/meta.json`; the CG/trajectory residue numbers are sequential 1..N per chain. The analysis labels results with
  the original numbering.
- Drafts are inspect-only. Creating a run copies the cleaned PDB into the run directory.
- One name is not an identity; the 12-hex run id is. Do not infer a run directory from the display name.
- The two-molecule topology keeps separate `moleculetype` entries per chain; the elastic network is intra-chain and
  must stay that way unless a covalent link is explicitly intended.
- Contact analysis opens the production XTC through a temporary symlink so MDAnalysis' `*_offsets.npz` cache never
  appears in the run tree. Do not point MDAnalysis directly at `md/prod.xtc`.
- The analysis summary and CSVs are derived outputs. Never edit GROMACS outputs or the trajectory in place.
- `run.json` is written atomically. Browser polling reads the manifest; the worker is the only writer of stage state.
- Validation at trust boundaries: PDB extension/type/size, no altlocs, standard amino acids only, at least two
  protein chains, known membrane chains, numeric range checks, whitelisted log/download names.
- Tool resolution: `PROT_CPLX_GROMACS` and `config/tools.json` are explicit declarations; an invalid declared path is
  unavailable and is not silently replaced.

## Engineering rules

- Read `docs/HANDOFF.md` before the first edit. `docs/research/*` are evidence notes; update them when a pipeline
  behaviour changes, not to make a test pass.
- Use the read tool for files, glob for paths, grep for contents. Do not use `cat`/`sed`/`grep` on source as a habit.
- Test against fixtures and temporary workspaces, never the developer's `workspace/`.
- A pipeline change needs a fast unit test of the logic and (before commit) one real short smoke run if the command
  or topology changes. Do not claim an MD stage works because a unit test builds a string.
- The browser has no build step. Python/template/JS edits are live on refresh; Python changes require a dashboard
  restart. Static assets are served with revalidation; the UI polls.
- Keep the scientific labels honest: retained/mixed/lost are heuristics; energy is not ΔG; one trajectory is not
  validation. Hotspot = follow-up ranking, not validated functional importance.
- Do not add a dependency for something the standard library or installed stack already does. Do not add a build tool.
- If a tool needs a different GROMACS or patched executable, declare it; never silently substitute.

## Do not

- Delete simulation data, mutate `input/complex.pdb`, or rewrite completed stage outputs to stand in for a re-run.
- Use `insane -orient`; it failed to upright the tested TM dimer.
- Install GitNexus or a similar index here. Navigation is grep/glob/read.
- Run destructive controls against the live workspace. Use a temporary workspace or fixture.
- Start a replacement dashboard on the DSH port (3080) or the detergent dashboard's port (5000). This dashboard
  defaults to 5010.
- Commit or push as part of an agent task unless the user asks; if committing, run the checks first.

## Verify

```bash
.venv/bin/python -m pytest -q                 # fast suite, no MD
/mnt/data/wee/detergent-md-gui/.venv/bin/ruff check src tests   # ruff is in the sibling venv on this host
```

A real short smoke run for 1AFO can be made from the UI ("Use the glycophorin A example", 0.1 ns production) or by
following `docs/research/cg-pipeline-recipe.md`. After a pipeline change, check that no `step*.pdb` or
`*_offsets.npz` files remain in the run tree and that a completed run's production log has no `LINCS WARNING`.
