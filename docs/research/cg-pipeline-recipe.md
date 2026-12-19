# CG MD pipeline recipe: Martini 3 membrane embedding and chain-pair interaction energies (1AFO proof)

Status: **tested end to end on 2026-12-18** in `/tmp/cg-scout/prepared` with the local tools
listed below. Every command, flag, warning and number in this document comes from a run that
executed on this machine; unverified items are collected in
[What remained uncertain](#what-remained-uncertain). This is a pipeline proof, **not** a
scientifically converged simulation: the production leg is only 20 ps (1000 steps).

The tested system is 1AFO (glycophorin A transmembrane dimer, chains A/B) in a 9 x 9 x 10 nm
POPC bilayer at 0.15 M NaCl, Martini 3, 7302 CG beads. Short results: EM converged in 149
steps; 10 ps NVT + 10 ps NPT + 20 ps production on one GPU; a CPU energy rerun gave cross-chain
`LJ-SR = -214.8 kJ/mol` and `Coul-SR = +2.72 kJ/mol` (mean of 11 frames; negative = attractive).
The protein stayed intact and the chains did not overlap.

## Short version (the sequence that worked)

Run from the run directory (`/tmp/cg-scout/prepared`), with helper scripts from
`/tmp/cg-scout/scripts` (full source in [Appendix A](#appendix-a-tested-helper-scripts)):

```bash
export GMX=/usr/local/gromacs/2026.3/bin/gmx
export VENV=/mnt/data/wee/detergent-md-gui/.venv
export ITP=/mnt/data/wee/detergent-md-gui/references/M3-Lipid-Parameters/ITPs
export SCRIPTS=/tmp/cg-scout/scripts
export PATH="$VENV/bin:$PATH"
# (starting from an empty run directory, also: mkdir -p mdp analysis)

# 1. parameterise both chains, Martini 3, elastic network, no external DSSP binary
martinize2 -f input/1afo.pdb -model 1 -ignh -o protein.top -x protein.pdb \
  -ff martini3001 -elastic -dssp > martinize2.log 2>&1

# 2. pre-orient the CG dimer: longest backbone principal axis -> +z
$VENV/bin/python $SCRIPTS/orient_protein.py protein.pdb protein_oriented.pdb

# 3. force-field wrapper (the M3 ITP release has no "martini.itp")
cat > martini.itp <<EOF
#include "$ITP/martini_v3.0.0.itp"
#include "$ITP/martini_v3.0.0_ffbonded_v2.itp"
#include "$ITP/martini_v3.0.0_phospholipids_PC_v2.itp"
#include "$ITP/martini_v3.0.0_solvents_v1.itp"
#include "$ITP/martini_v3.0.0_ions_v1.itp"
EOF

# 4. embed in POPC / W / 0.15 M NaCl; box 9 x 9 x 10 nm
insane -f protein_oriented.pdb -o system.gro -p insane.top \
  -x 9 -y 9 -z 10 -l POPC -sol W -salt 0.15 -charge auto \
  -pbc rectangular -center > insane.log 2>&1

# 5. repair insane's rudimentary top/gro and build the index
$VENV/bin/python $SCRIPTS/fix_ion_names.py system.gro
$VENV/bin/python $SCRIPTS/make_system_top.py insane.top topol.top molecule_0.itp molecule_1.itp
$VENV/bin/python $SCRIPTS/make_index.py system.gro topol.top index.ndx

# 6. write the five MDPs in section 6 into mdp/

# 7. EM (CPU), NVT / NPT / production (GPU), and energy rerun (CPU)
$GMX grompp -f mdp/em.mdp   -c system.gro -p topol.top -n index.ndx -o em.tpr
$GMX mdrun  -deffnm em -ntomp 4

$GMX grompp -f mdp/nvt.mdp  -c em.gro  -p topol.top -n index.ndx -o nvt.tpr
$GMX mdrun  -deffnm nvt -nb gpu -gpu_id 0 -ntomp 4

$GMX grompp -f mdp/npt.mdp  -c nvt.gro -t nvt.cpt -p topol.top -n index.ndx -o npt.tpr
$GMX mdrun  -deffnm npt -nb gpu -gpu_id 0 -ntomp 4

$GMX grompp -f mdp/prod.mdp -c npt.gro -t npt.cpt -p topol.top -n index.ndx -o prod.tpr
$GMX mdrun  -deffnm prod -nb gpu -gpu_id 0 -ntomp 4

$GMX grompp -f mdp/rerun.mdp -c prod.gro -t prod.cpt -p topol.top -n index.ndx -o rerun.tpr
$GMX mdrun  -s rerun.tpr -rerun prod.xtc -deffnm rerun -nb cpu -ntomp 4

printf 'Coul-SR:Protein_A-Protein_B\nLJ-SR:Protein_A-Protein_B\n0\n' | \
  $GMX energy -f rerun.edr -o analysis/interaction.xvg
```

The minimum changes without which this does **not** work:

1. Supply `martini.itp`; martinize2 includes it but the M3 ITP release has no such file.
2. Give martinize2 secondary structure (`-dssp`, which used mdtraj, or `-ss`); otherwise it
   refuses to write output without `-maxwarn`.
3. Pre-orient the protein and use insane `-center`, **not** insane `-orient` (section 4).
4. Insane's `-p` output is not directly usable: it overwrites the top with `Protein 1` and
   writes `NA+`/`CL-`, while martinize2 produced `molecule_0`/`molecule_1` and the M3 ion
   moleculetypes are `NA`/`CL`. Patch the top and the `.gro` (section 5).
5. `energygrps` cannot run with GPU nonbonded; do a CPU `mdrun -rerun` on the production
   trajectory (section 8).

## 1. Environment and versions

| item | tested value |
|---|---|
| Python / venv | `/mnt/data/wee/detergent-md-gui/.venv/bin/python` 3.12.9 |
| vermouth / martinize2 | 0.15.0 (`-ff martini3001` is the default) |
| insane | 1.2.0 |
| MDAnalysis / mdtraj | 2.9.0 / 1.11.2 |
| numpy / scipy | 2.2.6 / 1.16.1 |
| GROMACS | 2026.3 at `/usr/local/gromacs/2026.3/bin/gmx`; **MPI + CUDA** build, OpenMPI 4.1.2, CUDA 13.2 |
| DSSP binary | **not installed** (`dssp`/`mkdssp` not on PATH); `mdtraj` is installed, so `-dssp` uses mdtraj |
| GPUs | 4 visible: 3 x RTX 2080 Ti + 1 x RTX 5000 Ada; all timing below used GPU 0 (RTX 2080 Ti) |
| CPU threads | 72 logical CPUs; runs used `-ntomp 4` |

GROMACS is an **MPI build without thread-MPI**: `-ntmpi` fails with
`Setting the number of thread-MPI ranks is only supported with thread-MPI and GROMACS was
compiled without thread-MPI`. Run `gmx` directly as one MPI rank and select OpenMP threads
with `-ntomp`. Multi-rank `mpirun` was not tested.

The repository already bundles byte-identical copies of the five ITPs used here in
`src/prot_cplx/forcefields/martini3/` (verified with `cmp` against
`/mnt/data/wee/detergent-md-gui/references/M3-Lipid-Parameters/ITPs/`). The dashboard should
generate the wrapper from that packaged directory (`AppConfig.forcefield`), not from the
reference checkout.

## 2. Input, parameterisation and secondary structure

### 2.1 What 1AFO actually is

`/tmp/1afo.pdb` is an NMR ensemble of **20 models**. Model 1 has chains A and B with
**40 residues each (numbered 62-101)**, 1322 atoms including hydrogens. The `HELIX` records
cover residues 72-98 (27 residues); the rest of the 40-residue construct is present too.
(The task description said "~23 residues each"; that is not what this PDB contains. The CG
model contains all 40 residues per chain.)

Always select the model explicitly and ignore input hydrogens:

```bash
martinize2 -f input/1afo.pdb -model 1 -ignh -o protein.top -x protein.pdb \
  -ff martini3001 -elastic -dssp > martinize2.log 2>&1
```

Result: exit 0, no warnings, **182 CG beads** (`protein.pdb`: 91 atoms per chain, 40 `BB`
beads per chain), and two molecule ITPs:

* `protein.top`:
  ```
  #include "martini.itp"
  #include "molecule_0.itp"
  #include "molecule_1.itp"
  [ molecules ]
  molecule_0    1
  molecule_1    1
  ```
* `molecule_0.itp` / `molecule_1.itp`: 91 atoms each, own moleculetype (`molecule_0 1`,
  `molecule_1 1`), backbone constraints and a per-chain elastic network (default 700
  kJ/mol/nm^2, 0.9 nm upper cutoff): **89 rubber-band bonds in molecule_0 and 99 in
  molecule_1** (the chains differ slightly in conformation, so a different number of BB
  pairs falls under the cutoff). With the default `-eunit molecule` all elastic bonds are
  **inside one chain** (max atom index 91 in both ITPs); there are no cross-chain bonds.
* `-ss` was not passed here; `-dssp` without an executable uses mdtraj's pure-Python DSSP.
  The resulting 80-character full-system SS string written into the ITP header is
  `CCCSCCSSCCHHHHHHHHHHHHHHHHHHHHHHHHHHHSCCCCCSCCSCCSHHHHHHHHHHHHHHHHHHHHHHHHHHHCCC`
  (two 27-residue `H` runs at residues 72-98 of each chain, matching the `HELIX` records).
* Wall time for martinize2: **4.9 s** on the final prepared run (9.8 s on the first cold run
  of the same command on the extracted model 1); user CPU ~14 s. `-dssp` itself is a small
  part of that.

`-model 1` on a single-model PDB without `MODEL` records also worked in a check. Without
`-model`, martinize2 still read two chains from the 20-model file and the first beads matched
model 1, but selecting the model explicitly is the safe habit. Feeding it an already-CG PDB
fails with `Can't find isomorphism ...`; feed the atomistic structure.

### 2.2 Secondary structure: what is required and what `-ss` accepts

No DSSP executable is installed. `-ss`/`-dssp` is **not optional**: without either, martinize2
prints a `missing-flag` warning and ends with
`ERROR ... 1 warnings were encountered after accounting for the -maxwarn flag. No output files
will be written.` Use `-maxwarn` only if you really mean all-coil; mis-assigned SS changes
the bonded terms.

Tested variants (input: model 1 atomistic PDB, two chains x 40 residues):

| invocation | exit | observed SS in ITP header |
|---|---|---|
| no SS flag | 1 | warning `missing-flag`; no files written |
| `-dssp` (no argument) | 0 | mdtraj DSSP, 80-char string above; matches HELIX 72-98 |
| `-ss H` | 0 | one letter is repeated for all 80 residues |
| `-ss "$(python -c "print('E'*40)")"` | 0 | 40 chars (one-chain length) are applied to **each** chain |
| `-ss` with an 80-char string | 0 | used as-is for the whole system (first 40 = chain A, last 40 = chain B) |
| `-ss` with a 27-char string | 1 | `ValueError: The length of the sequence (27) does not match the number of residues in the selection (80).` |
| `-ss ss.txt` (a filename) | 1 | **not a file option**: treated as the literal 6-char sequence; same `ValueError ... (6) ... (80)` |

So: a single letter expands to all residues; a sequence of length = residues per chain is
duplicated across equal-length chains; a full-system sequence works; a path does not. The
`-ss` file route does **not** exist in vermouth 0.15.0. `-dssp <exe>` with an explicit
binary was not tested because no DSSP binary exists here.

## 3. Force-field includes and the `martini.itp` wrapper

`martinize2 -ff martini3001` **does add an include itself**: `#include "martini.itp"` at the
top of `protein.top`. It does **not** add the M3 force-field files, `[ defaults ]` or
`[ atomtypes ]`, and the M3 ITP release has **no `martini.itp`**. Without the wrapper, grompp
cannot even parse the molecule ITPs (observed fatal:
`Syntax error - File molecule_0.itp, line 13 ... Invalid order for directive moleculetype`).
The wrapper used here (absolute paths; the same content is what the dashboard should generate
from `config.forcefield`):

```ini
; martini.itp  -- required wrapper for martinize2 output and insane's generated top
; ORDER MATTERS: nonbonded parameters, then the #define bonded macros, then topologies
; that use the named bond/angle types.
#include "/mnt/data/wee/detergent-md-gui/references/M3-Lipid-Parameters/ITPs/martini_v3.0.0.itp"
#include "/mnt/data/wee/detergent-md-gui/references/M3-Lipid-Parameters/ITPs/martini_v3.0.0_ffbonded_v2.itp"
#include "/mnt/data/wee/detergent-md-gui/references/M3-Lipid-Parameters/ITPs/martini_v3.0.0_phospholipids_PC_v2.itp"
#include "/mnt/data/wee/detergent-md-gui/references/M3-Lipid-Parameters/ITPs/martini_v3.0.0_solvents_v1.itp"
#include "/mnt/data/wee/detergent-md-gui/references/M3-Lipid-Parameters/ITPs/martini_v3.0.0_ions_v1.itp"
```

Why this order: the M3 lipid ITPs use **named** bond/angle types (`b_C1_C1_mid`, ...)
defined as `#define` macros in `martini_v3.0.0_ffbonded_v2.itp`; gromacs preprocessing is
sequential, so `ffbonded_v2` must precede the lipid ITPs (this is exactly the
M3-Lipid-Parameters README warning). `martini_v3.0.0.itp` supplies `[ defaults ]` and
`[ atomtypes ]`. POPC needs the **M3 Lipidome** `martini_v3.0.0_phospholipids_PC_v2.itp`
(12 beads, M3 bead names NC3/PO4/GL1/GL2/C1A/D2A/C3A/C4A/C1B/C2B/C3B/C4B). Water `W` comes
from `..._solvents_v1.itp`; ions `NA`/`CL` come from `..._ions_v1.itp`.

After the final top correction (section 5), grompp parsed this with **0 warnings** and one
informational NOTE (`verlet-buffer-pressure-tolerance is ignored when
verlet-buffer-tolerance < 0`, caused by the intentional `verlet-buffer-tolerance = -1`).

The final `topol.top` built for the prepared run:

```
#include "martini.itp"
#include "molecule_0.itp"
#include "molecule_1.itp"

[ system ]
1AFO glycophorin A transmembrane dimer in POPC (Martini 3, insane)

[ molecules ]
molecule_0        1
molecule_1        1
POPC            131
POPC            133
W              3866
NA               41
CL               45
```

(264 POPC = 131 upper + 133 lower leaflet; 7302 atoms total; net charge 0: protein +4,
41 Na+ and 45 Cl- = -4.)

## 4. Orientation: do not rely on `insane -orient`; pre-align and use `-center`

The CG protein as produced by martinize2 lies with the helix-bundle long axis almost in the
xy plane (long principal axis **87.9 degrees from z**), so it must be turned upright before
embedding. Insane's `-orient` did **not** do that for this dimer. Tests (same box, flags
otherwise; protein coordinates analysed after embedding):

| run | flags | long axis angle to z | protein centroid (nm) | box centre (nm) | membrane z midplane (nm) |
|---|---|---|---|---|---|
| input CG PDB | - | 87.9 deg | (-0.09, -0.02, -0.01) | - | - |
| A | `-orient -center` | 84.3 deg | (4.158, 4.290, 4.885) | (4.5, 4.5, 5.0) | 5.00 |
| B | `-center` only | 87.9 deg | (4.500, 4.500, 5.000) | (4.5, 4.5, 5.0) | 5.00 |
| C | `-orient` only | 84.3 deg | (4.158, 4.290, 4.87) | (4.5, 4.5, 5.0) | 5.00 |
| D (recommended) | pre-aligned + `-center` | **2.0 deg** | (4.500, 4.500, 5.317) | (4.5, 4.5, 5.0) | 5.32 |

Findings:

* `-orient` **did not upright the dimer** (84 deg from z, effectively still sideways); it
  rotated around/near the long axis instead, which is what one expects from an algorithm that
  aligns a hydrophobic-surface centre: for a symmetric TM helix bundle any rotation about
  the helix axis has a similar hydrophobic profile. No warning was printed by insane 1.2.0
  for this; the source code itself contains the comment "This doesn't actually work very
  well...".
* With `-orient`, the **geometric centroid is left off-centre**: (4.158, 4.290, 4.885) nm
  with `-center` (i.e. -0.34, -0.21, -0.12 nm from box centre); `-orient` only puts the
  apolar-weighted surface centre at the origin. `-orient` + `-center` therefore does not
  leave the protein centred.
* Geometry is not damaged by `-orient`: sorted pairwise bead distances differed by at most
  0.0013 nm (gro rounding); chains stayed at 0.371 nm minimum separation. The issue is
  orientation/centring, not integrity.
* With the recommended pre-alignment + `-center` only, the protein's long axis is 2.0 deg
  from z, x/y centroid = box centre, and the **protein centroid sits on the membrane
  midplane**. Note the midplane itself is at z = **5.317 nm**, not 5.0 nm: insane first
  centres the protein centroid on the membrane and then re-centres the combined
  protein+membrane bounding box in z; with an asymmetric protein the membrane midplane is
  shifted. Analyse the membrane via lipid z (or headgroup beads), never assume z = Lz/2.
  In production the box changed (section 7), so the midplane moved again.

The recommended alignment step (tested) uses numpy PCA of the CG `BB` beads and writes
`protein_oriented.pdb`; the full script is [Appendix A](#appendix-a-tested-helper-scripts):

```bash
$VENV/bin/python $SCRIPTS/orient_protein.py protein.pdb protein_oriented.pdb
# aligned 182 atoms; used 80 BB beads; principal-axis variance fraction 0.711
```

Alternatives checked: `gmx editconf -princ` fails in this build with
`Fatal error: Cannot read from input` (with or without a box, from PDB or boxed GRO);
`gmx editconf -align 0 0 1` aligns the *smallest* principal axis to the vector, giving a
76 deg-long-axis result here; `-rotate 0 90 0` only rotates about y and is not a general
fix. For the dashboard: if `orientation == "keep"`, do not rotate; if `"auto"`, run the PCA
on BB beads of the selected `membrane_chains` (all chains for 1AFO). For a complex with a
large soluble domain, all-BB PCA may follow the soluble domain rather than the TM helices;
consider restricting the PCA to predicted TM segments or requiring user confirmation (see
[What remained uncertain](#what-remained-uncertain)).

## 5. Membrane embedding with insane 1.2.0 and topology repair

### 5.1 Exact embedding command and output

```bash
insane -f protein_oriented.pdb -o system.gro -p insane.top \
  -x 9 -y 9 -z 10 -l POPC -sol W -salt 0.15 -charge auto \
  -pbc rectangular -center > insane.log 2>&1
```

Wall time: **0.62 s**. Complete insane log:

```
; X: 9.000 (12 bins) Y: 9.000 (12 bins) in upper leaflet
; X: 9.000 (12 bins) Y: 9.000 (12 bins) in lower leaflet
; 131 lipids in upper leaflet, 133 lipids in lower leaflet
; NDX Solute 1 182
; Charge of protein: 4.000000
; NDX Membrane 183 3350
; Charge of membrane: 0.000000
; Total charge: 4.000000
; NDX Solvent 3351 7302
; NDX System 1 7302
```

Result: 182 protein atoms + 264 POPC (131 upper + 133 lower), 3866 W, 41 NA+, 45 CL- =
**7302 atoms**, box **9 x 9 x 10 nm** (rectangular; nine box-vector fields in the gro tail),
net charge 0. No warnings. The protein order is unchanged (chain A atoms 1-91, chain B
92-182; INSANE's `NDX Solute 1 182`), which is what makes later atom-range index groups
valid. Residue numbers in the gro are renumbered per chain (both chains use residues 1-40);
the gro has no chain ID, so `gmx make_ndx` selections by residue range would select both
chains — use atom ranges (`a 1-91`, `a 92-182`) or generate the index file directly.

Flags explained:

* `-l POPC` puts POPC in both leaflets (with `-u`/`-l` you can make them asymmetric).
* `-sol W` with M3's single-bead water; `-salt 0.15 -charge auto` adds Na+/Cl- to 0.15 M
  and neutralises the +4 protein charge. Ions were named `NA+` and `CL-` by insane.
* `-pbc rectangular` with explicit `-x/-y/-z`; `-center` centres the protein in the
  membrane; **no `-orient`** (section 4).
* `-x 9 -y 9 -z 10`: the requested 8-10 nm range. The repository's auto-box defaults for
  1AFO would be 10 x 10 x 12 nm (`structure.py`'s rule on the ~5.9 nm atomistic longest
  extent; the CG long extent is 5.66 nm). I also tested that larger default box: 319 POPC, 6466 W, 69 Na+, 73 Cl-,
  **10618 atoms**, grompp clean, EM converged in 173 steps (Fmax 728 kJ/mol/nm, E =
  -225625 kJ/mol); MD was not run at 10 x 10 x 12. Both boxes work mechanically; counts and
  cost scale with volume/area.

M3 lipid names: **POPC is recognised by insane 1.2.0** and its built-in POPC template uses
the M3 bead naming (NC3, PO4, GL1, GL2, C1A, D2A, C3A, C4A, C1B, C2B, C3B, C4B), matching
the M3 Lipidome `martini_v3.0.0_phospholipids_PC_v2.itp` POPC topology; grompp found all
parameters. Insane only supplies embedding geometry and molecule names — the interaction
parameters come from the ITPs. Other M3 lipid names were not tested. Water is `W`; ions are
written as `NA+`/`CL-`.

### 5.2 The `-p` trap: it overwrites, and the output is not directly usable

Contrary to "append counts to an existing topology", passing `-p insane.top` **writes a new
rudimentary top file from scratch** (it overwrote a prepared `topol.top` in an earlier
test). It contains only `#include "martini.itp"`, a `[ system ]` block and a `[ molecules ]`
block that lists the entire solute as a single `Protein 1`, plus `NA+`/`CL-`. Also grompp
compares atom names between `.gro` and `.top`: the M3 ion ITPs use residue name `ION` and
atom names `NA`/`CL`, while the gro from insane has residue/atom names `NA+`/`CL-`. Left
uncorrected, grompp emits 20+ `atom name ... does not match (NA - NA+)` messages, summarises
`WARNING ... 86 non-matching atom names; atom names from topol.top will be used; atom names
from system.gro will be ignored` and then aborts with `Fatal error: Too many warnings (1)`.
The correct fix is to rename both the top entries and the gro fields, not to use `-maxwarn`:

```bash
$VENV/bin/python $SCRIPTS/fix_ion_names.py system.gro
# ION  NA / ION  CL in the gro (resname + atomname fields of the NA+/CL- lines)
$VENV/bin/python $SCRIPTS/make_system_top.py insane.top topol.top molecule_0.itp molecule_1.itp
# replaces "Protein 1" by molecule_0 1 + molecule_1 1; NA+ -> NA; CL- -> CL;
# emits #include "martini.itp" + the molecule ITPs and a [ molecules ] block
$VENV/bin/python $SCRIPTS/make_index.py system.gro topol.top index.ndx
```

After these, all grompp calls in section 7 returned exit 0 with only the expected NOTE.
The top has `molecule_0 1` / `molecule_1 1`; the order must stay protein first (atoms 1-182)
then lipids, water and ions, matching `system.gro`. The molecule counts are
`POPC 131`, `POPC 133`, `W 3866`, `NA 41`, `CL 45`.

### 5.3 Index file (`index.ndx`)

Built by `make_index.py` from the chain ITP atom counts and the top's `[ molecules ]`
(not by residue numbers). Groups:

| group | atom range | size | purpose |
|---|---|---|---|
| `Protein_A` | 1-91 | 91 | chain A (molecule_0) |
| `Protein_B` | 92-182 | 91 | chain B (molecule_1) |
| `Protein` | 1-182 | 182 | all protein |
| `Membrane` | 183-3350 | 3168 | POPC |
| `Solvent` | 3351-7302 | 3952 | W + Na+ + Cl- |
| `Rest` | 1-3350 | 3350 | protein + POPC (M3 default `tc-grps` partner) |
| `System` | 1-7302 | 7302 | all |

`-n index.ndx` was passed to every grompp. It is required because the MDPs use
`tc-grps = Solvent Rest` and `comm-grps = Rest Solvent`, and the rerun TPR adds
`energygrps = Protein_A Protein_B`. GROMACS creates a third, lower-case energy group
`rest` (the complement of the listed energy groups) automatically; it is distinct from the
index group `Rest` used for temperature coupling. Do not confuse them when reading the
`gmx energy` menu.

## 6. Minimal working MDP settings (Martini 3, GROMACS 2026.3)

All legs used reaction-field electrostatics and the standard M3 Lipidome protocol values
(loaded from the reference file `references/M3-Lipid-Parameters/tools/resources/martini_v3.0_prod.mdp`),
except for the GROMACS-2026 changes noted below. Common interaction settings:

| setting | value | note |
|---|---|---|
| `dt` | 0.02 ps | 20 fs (stable here; 30-40 fs exists for Martini but not tested) |
| `constraints` | `none` | only H-bond conversion; the ITP's own `[ constraints ]` (backbone LINCS) are always enforced |
| `cutoff-scheme` | `Verlet` | required for GPU |
| `nstlist` | 20 | official M3 recommendation |
| `rlist` | 1.35 nm | with `verlet-buffer-tolerance = -1` (fixed buffer; reduces membrane undulation artefacts) |
| `verlet-buffer-tolerance` | -1 | produces the harmless grompp NOTE about pressure tolerance |
| `vdw_type` / `vdw-modifier` | `cutoff` / `Potential-shift-verlet` | `rvdw = 1.1` |
| `coulombtype` / `rcoulomb` | `reaction-field` / 1.1 nm | `epsilon_r = 15`, `epsilon_rf = 0` |
| `tcoupl` / `tc-grps` | `v-rescale` / `Solvent Rest` | `tau_t = 1.0 1.0`, `ref_t = 310 310` |
| `pcoupl` | `c-rescale`, `semiisotropic` | `tau_p = 4.0`, `ref_p = 1.0 1.0`, `compressibility = 3e-4 3e-4` |
| `nstpcouple` | omitted | GROMACS 2026 warning with the official 20 + tau_p 4; see below |
| `comm-mode` / `nstcomm` / `comm-grps` | `Linear` / 100 / `Rest Solvent` | nstcomm is a multiple of nstlist |
| `energygrps` | only in `rerun.mdp` | `Protein_A Protein_B`; not in GPU production |

Notes and deviations:

* The official M3-Lipid-Parameters production MDP sets `nstpcouple = 20` together with
  `tau_p = 4.0`. GROMACS 2026.3 grompp refuses that with
  `WARNING ... For proper integration of the C-rescale barostat, tau-p (4) should be at least
  25 times larger than nstpcouple*dt (0.4)` and then `Too many warnings (1)` unless
  `-maxwarn` is used. We removed `nstpcouple` (default -1, coupling every step) and kept
  `tau_p = 4.0`; grompp is then clean. The other clean option is keeping `nstpcouple = 20`
  and raising `tau_p` to at least 10 ps (not tested further).
* PME is an alternative (the M3 file comments say so). A 100-step NVT test with
  `coulombtype = PME`, `rcoulomb = 1.1`, `epsilon_r = 15`, `pme-order = 4`,
  `fourierspacing = 0.12`, `ewald-rtol = 0.001` ran on GPU with
  `mdrun -nb gpu -pme gpu` (2.10 s process wall; 3447.8 ns/day; only grompp notes about PME
  mesh load). It is **not** the primary recipe because with PME only the real-space part of
  Coulomb is decomposed into group-pair terms (section 8).
* `-po <leg>_out.mdp` was added to the tested grompp calls to inspect the processed MDP; it
  is optional.
* Tested MDPs for NVT/NPT/prod used output every 100 steps because the runs were 500-1000
  steps. For a real 1 ns / 100 ns run, set `nstxout-compressed`, `nstenergy` and `nstlog`
  from the run length (e.g. aim for at most ~1000 frames); see the backend section.

### 6.1 `mdp/em.mdp` (exact tested)

```
; Martini 3 energy minimisation (steepest descent)
integrator               = steep
emtol                    = 1000.0
emstep                   = 0.01
nsteps                   = 5000

nstlog                   = 100
nstenergy                = 100

cutoff-scheme            = Verlet
nstlist                  = 20
rlist                    = 1.35
verlet-buffer-tolerance  = -1
pbc                      = xyz

coulombtype              = reaction-field
rcoulomb                 = 1.1
epsilon_r                = 15
epsilon_rf               = 0
vdw_type                 = cutoff
vdw-modifier             = Potential-shift-verlet
rvdw                     = 1.1

constraints              = none
constraint_algorithm     = Lincs
lincs-order              = 8
lincs-iter               = 2
lincs-warnangle          = 90
```

### 6.2 `mdp/nvt.mdp` (exact tested; 500 steps = 10 ps)

```
; Martini 3 NVT equilibration
integrator               = md
tinit                    = 0.0
dt                       = 0.02
nsteps                   = 500

nstxout                  = 0
nstvout                  = 0
nstfout                  = 0
nstlog                   = 100
nstenergy                = 100
nstxout-compressed       = 100
compressed-x-precision   = 100

cutoff-scheme            = Verlet
nstlist                  = 20
nsttcouple               = 20
rlist                    = 1.35
verlet-buffer-tolerance  = -1
pbc                      = xyz

coulombtype              = reaction-field
rcoulomb                 = 1.1
epsilon_r                = 15
epsilon_rf               = 0
vdw_type                 = cutoff
vdw-modifier             = Potential-shift-verlet
rvdw                     = 1.1

tcoupl                   = v-rescale
tc-grps                  = Solvent Rest
tau_t                    = 1.0 1.0
ref_t                    = 310 310

pcoupl                   = no
gen_vel                  = yes
gen_temp                 = 310
gen_seed                 = 20261218
continuation             = no

constraints              = none
constraint_algorithm     = Lincs
lincs-order              = 8
lincs-iter               = 2
lincs-warnangle          = 90

comm-mode                = Linear
nstcomm                  = 100
comm-grps                = Rest Solvent
```

### 6.3 `npt.mdp`, `prod.mdp`, `rerun.mdp` differences

`mdp/npt.mdp` is the NVT file with these changes (tested exact values):

```
nsteps                   = 500
pcoupl                   = c-rescale
pcoupltype               = semiisotropic
tau_p                    = 4.0
ref_p                    = 1.0 1.0
compressibility          = 3e-4 3e-4
gen_vel                  = no
continuation             = yes
```

`mdp/prod.mdp` is identical to NPT except `nsteps = 1000` (20 ps). `mdp/rerun.mdp` is
identical to production plus

```
energygrps               = Protein_A Protein_B
```

and was used with `-c prod.gro -t prod.cpt`. For a real run make `rerun.mdp` from the actual
production MDP so `nsteps` matches and only `energygrps` is added. Both NVT and NPT need the
index file because of `tc-grps`; production needs it for the same reason; rerun needs it for
`tc-grps` and `energygrps`.

## 7. Running GROMACS: commands, outputs, timings

```bash
export GMX=/usr/local/gromacs/2026.3/bin/gmx

$GMX grompp -f mdp/em.mdp   -c system.gro -p topol.top -n index.ndx -o em.tpr
$GMX mdrun  -deffnm em -ntomp 4

$GMX grompp -f mdp/nvt.mdp  -c em.gro  -p topol.top -n index.ndx -o nvt.tpr
$GMX mdrun  -deffnm nvt -nb gpu -gpu_id 0 -ntomp 4

$GMX grompp -f mdp/npt.mdp  -c nvt.gro -t nvt.cpt -p topol.top -n index.ndx -o npt.tpr
$GMX mdrun  -deffnm npt -nb gpu -gpu_id 0 -ntomp 4

$GMX grompp -f mdp/prod.mdp -c npt.gro -t npt.cpt -p topol.top -n index.ndx -o prod.tpr
$GMX mdrun  -deffnm prod -nb gpu -gpu_id 0 -ntomp 4

$GMX grompp -f mdp/rerun.mdp -c prod.gro -t prod.cpt -p topol.top -n index.ndx -o rerun.tpr
$GMX mdrun  -s rerun.tpr -rerun prod.xtc -deffnm rerun -nb cpu -ntomp 4
```

Every grompp returned exit 0 with the single harmless NOTE. EM results:
`Steepest Descents converged to Fmax < 1000 in 149 steps`, `Potential Energy =
-1.4181508e+05 kJ/mol`, `Maximum force = 8.7293829e+02 on atom 157`. NVT log shows one GPU
selected and `Using GPU 8x4 nonbonded short-range kernels`.

| leg | steps | simulated | mdrun-reported wall | whole-process wall (`time`) | performance | avg T (K) | avg P (bar) | other |
|---|---|---|---|---|---|---|---|---|
| EM | 149 (converged) | - | - | 2.06 s | - | - | - | E = -141815 kJ/mol; Fmax = 873 |
| NVT | 500 | 10 ps | 0.111 s | 2.12 s | 7805 ns/day | 318.8 | 318 (fixed box) | transient; see below |
| NPT | 500 | 10 ps | 0.114 s | 2.02 s | 7613 ns/day | 313.1 | -3.4 | Box-Z avg 10.046 nm, V 808.0 nm^3 |
| production | 1000 | 20 ps | 0.202 s | 2.12 s | 8579 ns/day | 310.5 | 7.8 | Box-Z avg 10.167 nm, V 802.0 nm^3 |
| rerun | 11 frames | 20 ps | 0.030 s | 1.80 s | - | - | - | CPU, energy groups |
| PME test | 100 | 2 ps | 0.051 s | 2.10 s | 3448 ns/day | - | - | GPU, `-pme gpu` |

Interpretation and caveats:

* The process wall times include ~1.5-1.9 s of GROMACS/MPI startup; simulated wall is the
  `Time:` line in the log. This 7302-bead system on one RTX 2080 Ti with 4 OpenMP threads
  does ~0.2 ms/step, i.e. ~8000 ns/day with reaction-field, ~3400 ns/day with PME.
* The 10 ps NVT average temperature is high (318.8 K): temperature went 310.3 K (step 0) ->
  330.9 K (2 ps) -> ~318.5 K (4-8 ps) -> 316.0 K (10 ps) while the potential fell from
  -141809 to -146382 kJ/mol (initial bonded strain from EM relaxing). This is a short-leg
  transient, not a thermostat failure; NPT and production settle to 313.1 and 310.5 K.
  Real equilibration (the dashboard default is 1 ns) should be used before trusting
  averages. NVT pressure is not meaningful with a fixed box.
* Production energy conservation over the 20 ps: `Conserved energy drift: 1.92e-03
  kJ/mol/ps per atom`; final box **8.85197 x 8.85197 x 10.23419 nm** (from prod.gro).
  Production average potential -148759 kJ/mol.
* Note the output cadence (`nstxout-compressed = 100`) was for these 500/1000-step tests;
  at 100 ns this would be 50,000 frames. Template it from the run length in the backend.
* Flag details: `-nb gpu -gpu_id 0` uses one GPU; do **not** pass `-ntmpi` (MPI build
  without thread-MPI). For a CPU run use `-nb cpu` and no `-gpu_id`. `EM` was run on CPU
  (fast enough; GPU not needed). X11/`hwloc` lines on stderr are harmless.
* GPUs on the host: 4 visible; `gmx` log confirmed `PP tasks will do non-perturbed short-ranged
  interactions on the GPU` and `PP:0` mapped to the one task.

## 8. Chain-pair interaction energies (CPU rerun + `gmx energy`)

### 8.1 Why rerun and not `energygrps` in production

Putting `energygrps = Protein_A Protein_B` in the production MDP and asking for GPU
nonbonded fails (tested):

```
Nonbonded interactions on GPUs are not supported:
  Multiple energy groups is not implemented for GPUs.
```

It requires `-nb cpu` (the entire nonbonded force evaluation on CPU). For a long production
this is slow, so the supported route here is: run normal GPU production **without**
`energygrps`, then build a rerun TPR (same settings + `energygrps`) and compute energies on
the trajectory with `mdrun -rerun` and `-nb cpu`. (The project's old guide in
`detergent-md-gui` records the same GPU limitation.)

### 8.2 Commands and output

```bash
$GMX grompp -f mdp/rerun.mdp -c prod.gro -t prod.cpt -p topol.top -n index.ndx -o rerun.tpr
$GMX mdrun  -s rerun.tpr -rerun prod.xtc -deffnm rerun -nb cpu -ntomp 4
# reads frames 0..10 at 0..20 ps (11 frames), exit 0

printf 'Coul-SR:Protein_A-Protein_B\nLJ-SR:Protein_A-Protein_B\n0\n' | \
  $GMX energy -f rerun.edr -o analysis/interaction.xvg
```

`gmx energy` menu entries in `rerun.edr` (relevant part; term numbers 17 and 18):

```
  7  LJ-(SR)          8  Coulomb-(SR)
 15  Coul-SR:Protein_A-Protein_A         16  LJ-SR:Protein_A-Protein_A
 17  Coul-SR:Protein_A-Protein_B         18  LJ-SR:Protein_A-Protein_B
 19  Coul-SR:Protein_A-rest              20  LJ-SR:Protein_A-rest
 21  Coul-SR:Protein_B-Protein_B         22  LJ-SR:Protein_B-Protein_B
 23  Coul-SR:Protein_B-rest              24  LJ-SR:Protein_B-rest
 25  Coul-SR:rest-rest                   26  LJ-SR:rest-rest
```

The `gmx energy` output (mean over 11 frames) was:

```
Energy                      Average   Err.Est.       RMSD  Tot-Drift
-------------------------------------------------------------------------------
Coul-SR:Protein_A-Protein_B    2.71791        0.7    1.75061   -4.73854  (kJ/mol)
LJ-SR:Protein_A-Protein_B   -214.773        2.9    10.1342   18.4966  (kJ/mol)
```

Exact xvg column labels (selection order in the `printf` above):

```
@ s0 legend "Coul-SR:Protein_A-Protein_B"
@ s1 legend "LJ-SR:Protein_A-Protein_B"
```

Columns: time (ps), Coul-SR pair term (kJ/mol), LJ-SR pair term (kJ/mol). Per-frame values:

```
0.000000    6.944250  -218.548523
2.000000    4.306795  -232.664978
4.000000    3.984004  -213.915863
6.000000    3.856417  -208.615234
8.000000    1.582591  -224.333527
10.000000   1.784342  -228.487823
12.000000   1.570960  -201.189850
14.000000   1.686909  -210.036713
16.000000   1.964494  -216.522308
18.000000   0.847504  -208.514771
20.000000   1.368739  -199.672348
```

Computed directly from those 11 values (sample SD, ddof=1):

| quantity | mean | SD | min | max |
|---|---|---|---|---|
| `Coul-SR:Protein_A-Protein_B` | **+2.72** | 1.84 | +0.85 | +6.94 |
| `LJ-SR:Protein_A-Protein_B` | **-214.77** | 10.63 | -232.66 | -199.67 |
| sum (LJ + Coul) | **-212.05** | 10.18 | -228.36 | -198.30 |

(`gmx energy`'s `Err.Est.` and `RMSD` columns are as printed above; the table uses the
raw-frame sample SD. The 11 frames are correlated, so treat the SD as descriptive only.)

### 8.3 Sign and what is included

* GROMACS reports potential energies of interaction between the two groups. **Negative =
  attractive/favourable, positive = repulsive/unfavourable.** For this snapshot the LJ
  term is strongly attractive and the net Coulomb term is slightly repulsive; the sum
  (about **-212 kJ/mol**) is the nonbonded cross-chain interaction energy. This is one
  short trajectory (11 frames over 20 ps), not a converged binding energy and not evidence
  about affinity.
* Included: short-range Lennard-Jones (`LJ-SR`) and short-range Coulomb (`Coul-SR`) between
  every atom of `Protein_A` and every atom of `Protein_B`, with the M3 parameters.
  With `reaction-field` (tested), `Coul-SR` is the complete pair electrostatics in that
  approximation.
* NOT included: bonded, angle, dihedral, improper and constraint terms. **There are no
  cross-chain bonded or elastic-network terms in this prepared system**: the chains are
  separate molecules (`molecule_0`, `molecule_1`), and martinize2's default elastic network
  was generated per molecule (89 and 99 rubber bands in the two chain ITPs; atom indices
  <= 91 within each molecule). There are
  therefore also no exclusions between chains; the A-B pair term covers all A-B nonbonded
  pairs. If you ever use `-merge` or `-eunit all`, cross-chain elastic bonds would appear
  and would not be captured by these energy-group terms — don't for this analysis.
* No long-range dispersion correction is used (`DispCorr` is not set); with PME, the
  reciprocal-space `Coul.-recip.` energy is a global term not attributed to group pairs, so
  `Coul-SR:Protein_A-Protein_B` would then be real-space only. I verified the menu for a PME
  rerun: it lists `Coul.-recip.` as a separate global term plus the same group-pair terms.
  For pair-resolved Coulomb, keep reaction-field or report the caveat.
* The auto-created group `rest` (lower case) is the membrane + solvent complement. The
  `Protein_A-rest`, etc. terms were not used here. For a complex with more than two chains,
  put all chain groups in `energygrps` and extract each chain pair (not tested), or make a
  dedicated two-group rerun per pair.

Timing: the 11-frame rerun took 0.030 s of mdrun wall (1.80 s whole process including
startup), so rerunning a typical trajectory is cheap on this system; CPU cost scales with
atom count and frame count. For long trajectories consider rerunning a subsampled set of
frames and reporting the sampling honestly.

## 9. Protein integrity and chain overlap checks

Measured on `system.gro` (before EM), `em.gro` and the final `prod.gro`; distances are
minimum bead-centre distances over all bead pairs (chains defined by atom ranges 1-91 and
92-182). BB RMSD is after optimal rigid superposition of the 80 BB beads onto the initial
structure.

| structure | box (nm) | min A-B (nm) | chain COMs A-B (nm) | min protein-lipid (nm) | protein-lipid pairs < 0.25 nm | BB RMSD all/A/B vs initial (A) |
|---|---|---|---|---|---|---|
| system.gro | 9 x 9 x 10 | 0.372 | 1.450 | 0.213 | 2 | 0 / 0 / 0 |
| em.gro | 9 x 9 x 10 | 0.414 | 1.441 | 0.380 | 0 | 0.56 / 0.55 / 0.52 |
| prod.gro | 8.852 x 8.852 x 10.234 | 0.396 | 1.306 | 0.369 | 0 | 2.52 / 2.47 / 2.18 |

* Chains stay intact (91 beads each, minimum A-B separation ~0.37-0.41 nm throughout; the
  initial 0.372 nm is the starting CG geometry, not an overlap introduced by embedding).
  Chain COM separation changed from 1.45 to 1.31 nm; BB RMSD 2.5 A after 20 ps — the dimer
  remains associated with no chain crossing/dissociation.
* The initial embedding had two protein-lipid bead pairs closer than 0.25 nm (minimum 0.213
  nm); EM removed them (minimum 0.380 nm after EM; 0.369 nm at the end). A short EM before
  dynamics is therefore sufficient here. The lipid placement uses insane's default `-fudge`.
* The protein starts centred on the membrane midplane (centroid z 5.317 nm vs lipid z
  midpoint 5.32 nm) and ends near it (centroid z 5.467 nm, lipid z midpoint 5.41 nm); the
  membrane midplane is not the box centre (section 4). Protein z extent: 2.20-7.80 nm
  initially, 2.64-7.73 nm at the end; both chain termini protrude into water.

## 10. Gotchas checklist

1. **No DSSP**: pass `-dssp` (with no argument, mdtraj computes DSSP) or `-ss`; no flag means
   no output unless `-maxwarn`. `-ss` takes a sequence, not a filename; a path is treated as
   a literal sequence and fails the length check. Correct length is 1, one-chain length
   (duplicated per chain), or full-system length.
2. **`-model 1 -ignh`** for the NMR PDB; the actual construct is 40 residues per chain, not
   ~23.
3. **`martini.itp` is missing from the M3 ITP release** and martinize2's `#include
   "martini.itp"` is not optional. Create the wrapper; order nonbonded -> ffbonded -> lipid
   -> solvent -> ions. `ffbonded_v2` must come before lipid ITPs because they use its
   `#define` names.
4. **No `[ defaults ]`/`[ atomtypes ]` in molecule ITPs**; without the forcefield include,
   grompp fails at `[ moleculetype ]` with `Invalid order for directive moleculetype`.
5. **`insane -orient` is unreliable** (84 deg long axis here, off-centre centroid even with
   `-center`). Pre-align (PCA of BB) and use `-center`. `-orient` gave no warning.
   `gmx editconf -princ` is broken in this build (`Cannot read from input`); `-align` picks
   the shortest axis, not the longest.
6. **`-center` means protein centroid on the membrane midplane**, and the membrane midplane
   can sit off box-centre (5.32 vs 5.0 nm here) because insane re-centres the combined
   protein+membrane bounding box. Compute the membrane centre from lipid z, not box length.
7. **Insane `-p` overwrites and misnames**: writes `Protein 1` and `NA+`/`CL-`; martinize2
   made `molecule_0`/`molecule_1` and M3 ions are `NA`/`CL` (resname `ION`). Patch top and
   gro; otherwise grompp warns about 86 atom-name mismatches and aborts with `Too many
   warnings (1)`. Don't hide it with `-maxwarn`.
8. **Insane's gro has no chain IDs and duplicated residue numbers** (both chains 1-40);
   residue-range ndx selections would merge chains. Use atom ranges/ITP counts.
9. **GROMACS 2026 + c-rescale**: official M3 `tau_p = 4.0` with `nstpcouple = 20` is refused
   (`tau-p (4) should be at least 25 times larger than nstpcouple*dt (0.4)`). Omit
   `nstpcouple` (default -1; tested) or raise `tau_p` to >= 10 ps.
10. **Don't pass `-ntmpi`** to this MPI build; use `gmx` directly with `-ntomp` and
    `-gpu_id` (GPU) or `-nb cpu`. `-nb gpu` + `energygrps` is refused: `Multiple energy groups
    is not implemented for GPUs.` Use CPU `-rerun`.
11. **Reaction-field vs PME**: primary recipe uses reaction-field (`epsilon_r = 15`). PME
    works (100-step test) but makes `Coul-SR:groupA-groupB` real-space only; the global
    `Coul.-recip.` is not pair-resolved. Pair interaction energies therefore favour the
    reaction-field path.
12. **Energy group labels**: pair terms are `LJ-SR:Protein_A-Protein_B` and
    `Coul-SR:Protein_A-Protein_B` (with colon, `SR`), while the total terms are `LJ-(SR)`
    and `Coulomb-(SR)` (no colon). An extra `rest` group is created automatically.
13. **The `verlet-buffer-pressure-tolerance ... ignored` NOTE** appears with
    `verlet-buffer-tolerance = -1`; expected and harmless. The expected grompp summary is
    `There was 1 NOTE` and 0 warnings.
14. **NVT short-leg temperature** was 318.8 K average over the 10 ps test due to the
    starting bonded-strain transient; don't interpret short NVT as equilibrated. The 20 ps
    production is not a converged binding-energy measurement.
15. **GPU count/label**: `-gpu_id 0` selected the RTX 2080 Ti; 4 GPUs were visible. Use
    `tools.gpu_devices()`/`nvidia-smi` for allocation; the log confirms the selected GPU.

## 11. Recommended backend design (Flask dashboard, subprocess-based)

This section is a proposal for the scaffold in this repository; it was not implemented or
run as a Flask app here. It is aligned with the existing modules:
[config.py](../../src/prot_cplx/config.py) (`AppConfig.forcefield`, `runs_dir`,
`worker_enabled`), [tools.py](../../src/prot_cplx/tools.py) (`resolve_tools`, `ToolSet`,
`gpu_devices`), [settings.py](../../src/prot_cplx/settings.py) (`parse_run_settings`),
[structure.py](../../src/prot_cplx/structure.py) (cleaned first-model `complex.pdb`, chain
metadata) and [store.py](../../src/prot_cplx/store.py) (stage names, manifest fields,
`cancel_requested`, `seed`, `resolved_gpu_id`).

### 11.1 Shape

* Keep Flask request handlers short: validate with `settings.parse_run_settings()`, create a
  draft/run with `store`, return 202 with the run id. A **single background worker** (a
  single coordinator worker thread when `config.worker_enabled`, as store.py documents)
  takes queued runs and executes the six stages in order:
  `parameterize -> embed -> minimize -> equilibrate -> production -> analyse`.
* Every simulation step is an external process: `subprocess.Popen(argv, cwd=run_dir,
  stdout=log_file, stderr=subprocess.STDOUT, start_new_session=True)` with `argv` lists and
  **no `shell=True`**. The worker records the command line in the stage log, checks the
  return code, parses the output and updates the manifest through `store.mutate_run`.
* Run directory layout (flat, mirroring the tested layout so relative includes resolve):

  ```
  workspace/runs/<run_id>/
    manifest.json                  # store.py; stage status, seed, resolved_gpu_id, tool paths
    input/complex.pdb              # from structure.py
    logs/<stage>.log               # store.initial_stages already points here
    martini.itp                    # generated wrapper (absolute config.forcefield paths)
    molecule_0.itp ... molecule_N.itp  # martinize2 output
    protein.top protein.pdb protein_oriented.pdb
    insane.top system.gro topol.top index.ndx
    mdp/{em,nvt,npt,prod,rerun}.mdp
    em.* nvt.* npt.* prod.* rerun.*
    analysis/interaction.xvg analysis/energies.json
  ```

  Use the run directory as `cwd` for every command. The wrapper uses absolute paths into
  `config.forcefield`; the top refers to `martini.itp` and `molecule_*.itp` by name, so
  those files must stay in the run directory alongside every top that includes them.

### 11.2 Stage-by-stage contract

| stage | commands/argv (template) | outputs checked | failure/notes |
|---|---|---|---|
| `parameterize` | `[martinize2, '-f', 'input/complex.pdb', '-model', '1', '-ignh', '-o', 'protein.top', '-x', 'protein.pdb', '-ff', 'martini3001', '-elastic', '-dssp']`; then if `settings.orientation == 'auto'`: orient script on `protein.pdb` -> `protein_oriented.pdb` | files exist; parse `protein.top` `[ molecules ]` and `molecule_*.itp`; record chain bead counts/atom ranges; orientation angle from z recorded | non-zero exit -> fail with last log lines. `-dssp` (mdtraj) is the only SS source here; if mdtraj is unavailable, fail clearly rather than `-maxwarn`. `-dssp` output/SS string can be recorded from the ITP header |
| `embed` | write wrapper; `[insane, '-f', 'protein_oriented.pdb', '-o', 'system.gro', '-p', 'insane.top', '-x', str(box_xy), '-y', str(box_xy), '-z', str(box_z), '-l', 'POPC', '-sol', 'W', '-salt', f'{salt:g}', '-charge', 'auto', '-pbc', 'rectangular', '-center']`; run top/gro/index repair functions | parse insane log: protein atom range, lipid counts, total charge 0; parse final `topol.top` and `system.gro` atom count equality; index groups exist | never pass `-orient`; do not use insane's top directly; record box, counts, wrapper hash, index ranges |
| `minimize` | `[gmx, 'grompp', '-f', 'mdp/em.mdp', '-c', 'system.gro', '-p', 'topol.top', '-n', 'index.ndx', '-o', 'em.tpr']`; `[gmx, 'mdrun', '-deffnm', 'em', '-ntomp', threads]` | parse `converged to Fmax < ... in N steps`, potential, Fmax; em.gro exists | fail on grompp/mdrun non-zero; warn if max steps reached without convergence; EM runs on CPU |
| `equilibrate` | NVT then NPT, each `grompp` + `mdrun`. `grompp -f mdp/nvt.mdp -c em.gro -p topol.top -n index.ndx -o nvt.tpr`; `mdrun -deffnm nvt`; then `grompp -f mdp/npt.mdp -c nvt.gro -t nvt.cpt ...`; `mdrun -deffnm npt` | parse performance, T/P averages; check checkpoints and trajectories | `nsteps = round(equilibration_ns * 50_000)` total at dt 0.02 ps, split between NVT and NPT (e.g. half each; 1 ns -> 25,000 + 25,000 steps). Use `manifest['seed']` for `gen_seed` in NVT. GPU per `gpu_id` policy |
| `production` | `grompp -f mdp/prod.mdp -c npt.gro -t npt.cpt -p topol.top -n index.ndx -o prod.tpr`; `mdrun -deffnm prod ...` | parse `Finished mdrun`, performance, temperature/pressure, final box; `prod.xtc` exists | `nsteps = round(production_ns * 50_000)`; no `energygrps`; set trajectory/log/energy cadence from run length (aim for <= ~1000 frames) |
| `analyse` | build rerun TPR: `grompp -f mdp/rerun.mdp -c prod.gro -t prod.cpt -p topol.top -n index.ndx -o rerun.tpr`; `mdrun -s rerun.tpr -rerun prod.xtc -deffnm rerun -nb cpu -ntomp threads`; `gmx energy -f rerun.edr -o analysis/interaction.xvg` with stdin `Coul-SR:Protein_A-Protein_B\nLJ-SR:Protein_A-Protein_B\n0\n` | parse xvg legend/columns; compute mean/SD; write `energies.json` (means, SD, n frames, time range, exact labels, sign convention); also structural checks | `rerun.mdp` = production MDP + `energygrps`; never GPU for this; rerun frames must match the production box; for long/large runs subsample frames; only two-chain extraction is proven |

Settings mapping (all fields already validated by `settings.py`):

* `box_xy_nm`, `box_z_nm` -> insane `-x/-y/-z`; keep `-pbc rectangular`. The auto-box
  defaults from `structure.py` for 1AFO are 10 x 10 x 12 nm; this is larger than the 9 x 9 x
  10 nm tested end to end, but embedding + grompp + EM at 10 x 10 x 12 was verified (319
  POPC, 10618 atoms, EM 173 steps).
* `salt_molar` -> `-salt` (only NaCl tested); `temperature_K` -> `ref_t` (both tc groups),
  `gen_temp`; `lipid` -> `-l` (only `POPC` is currently allowed and tested).
* `membrane_chains` -> which chains' BB beads are used by the orientation PCA when
  `orientation == 'auto'`; `orientation == 'keep'` skips the rotation. Validate the fitted
  axis angle after rotation and record it. The tested recipe embeds **the whole complex**
  in the bilayer (1AFO is a TM-only dimer); leaving non-membrane chains out of the membrane
  is not tested (see [What remained uncertain](#what-remained-uncertain)).
* `gpu_id`: `None` -> pick a free GPU from `tools.gpu_devices()` (or `nvidia-smi`) and store
  in `manifest['resolved_gpu_id']`; `-1` -> CPU (`-nb cpu`, no `-gpu_id`); otherwise pass
  `-gpu_id N` with `-nb gpu`. Do not allocate the same GPU to concurrent production runs
  without an explicit allocator. EM and rerun are always CPU. Do not pass `-ntmpi`.
* `seed` (created with the run) -> `gen_seed` in NVT; record it in the manifest and the
  stage log. `equilibration_ns` and `production_ns` -> `nsteps = round(ns * 50_000)` at
  dt = 0.02 ps (1 ns = 50,000 steps). If NVT/NPT are split, each leg needs its own `nsteps`
  and `nstxout-compressed`/`nstenergy`/`nstlog` values; for short legs keep outputs frequent,
  for long production set them so the trajectory stays around 1000 frames.
* Insane applies random kicks by default (`-rand 0.1`); embedding reproducibility was not
  tested, so the backend should record the actual input files and generated outputs rather
  than promise bitwise reproducibility. GROMACS runs are expected to be reproducible given
  the same seed/inputs/TPR/GPU setup.

### 11.3 Subprocess runner and cancellation

```python
import os, shlex, signal, subprocess, time
from pathlib import Path

def run(argv, cwd, log_path, *, stdin_text=None, timeout=None, cancel_check=None):
    argv = [str(a) for a in argv]
    with open(log_path, 'a') as log:
        log.write('\n$ ' + ' '.join(shlex.quote(a) for a in argv) + '\n')
        log.flush()
        proc = subprocess.Popen(
            argv, cwd=cwd,
            stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT, text=True,
            start_new_session=True, env=os.environ.copy(),
        )
        if stdin_text is not None:
            proc.stdin.write(stdin_text)
            proc.stdin.close()
        deadline = None if timeout is None else time.monotonic() + timeout
        while proc.poll() is None:
            if cancel_check is not None and cancel_check():
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                raise StageCancelled()
            if deadline is not None and time.monotonic() > deadline:
                os.killpg(proc.pid, signal.SIGTERM)
                raise StageTimeout()
            time.sleep(1.0)
    if proc.returncode != 0:
        raise StageFailed(f'{Path(argv[0]).name} exited {proc.returncode}; see {log_path}')
```

(`StageFailed`, `StageCancelled` and `StageTimeout` are placeholder exceptions for the
pipeline module; the sketch shows the control flow, not tested code.)

`cancel_check` can read `store.read_run(config, run_id)['cancel_requested']` (the store's
`cancel_run` sets it; the worker kills the child process group and marks the stage/run
cancelled). GROMACS writes checkpoints (`.cpt`) every 15 min by default; for long
production, `mdrun -cpi <state>.cpt` resume is the natural extension, but checkpoint restart
was **not tested** here. Prefer marking a stage failed/cancelled and re-running it from its
start for the short legs; clean partial output files before a retry.

Use stage logs for user-visible progress; parse GROMACS's periodic `Step Time` lines to show
progress. Never parse progress by running simulation logic inside a request handler. Treat
return code 0 + expected files as success; the one grompp NOTE is expected and must not fail
the job; grompp warnings are fatal by default and should be surfaced, not bypassed with
`-maxwarn`. Validate before launching each stage (files exist, expected atom counts, charge,
GPU id) and after (parse the key numbers above). The existing `store.recover_interrupted`
requeues runs whose stage was running at a crash; since completed stages are kept, stage
functions must start from artifacts of the previous stage and clean their own stale outputs.

### 11.4 Performance expectations for scheduling

For this 7302-bead system on one RTX 2080 Ti with 4 OpenMP threads: ~0.20 ms/step
(reaction-field), ~8000 ns/day; EM (149 steps) in ~2 s process time; ~1.7 min per 10 ns;
~17 min per 100 ns; PME is ~2.3-2.5x slower here (~3400 ns/day). Insane + martinize2 +
preprocessing add ~6 s. The box 10 x 10 x 12 variant has 10,618 atoms; expect roughly 45%
more atoms and correspondingly lower ns/day. Measure on the actual GPU; these numbers are
for the tested box/GPU only.

## What remained uncertain

* Only **POPC** was tested; other M3 lipids/mixtures and other salt ions (K, Mg, ...) are
  untested. Insane 1.2.0's recognition of other M3 Lipidome names was not checked.
* The production is 20 ps and the interaction averages are 11 frames; nothing here is
  converged. The NVT leg did not reach 310 K in 10 ps. Real equilibration/statistical
  analysis (block averaging, multiple seeds, longer production) is needed for scientific
  conclusions.
* The scaffold's default box for 1AFO (10 x 10 x 12 nm) was verified through grompp + EM only;
  MD performance/timings at that box were not measured. Boxes much larger than the protein
  require more lipids/water; no other box size/geometry (e.g. hexagonal) was tested.
* Orientation `auto` was tested only on 1AFO. The PCA rule may align a soluble domain or a
  different principal axis for other membrane complexes; no OPM/PPM or TM-prediction check
  was done. `insane -orient` was tested only on this dimer; its failure is consistent with
  the source comment, but no other protein was tried.
* The tested recipe embeds **the entire complex** in the bilayer; both 1AFO chains are TM
  helices. `settings.membrane_chains` therefore only selects the orientation PCA here. If
  the dashboard must leave soluble chains in water while embedding only selected chains,
  that is untested and needs a different embedding/positioning strategy.
* `-ss`/`-dssp` on larger or uneven-chain complexes was not tested. `-ss` accepts 1,
  per-chain or full-system lengths here; unequal chain lengths may require a full-system
  string or mdtraj DSSP. `-dssp` with an explicit DSSP executable was not tested (no binary).
  `-maxwarn` behavior with missing SS was observed, not endorsed.
* The `-model` default on multi-model PDBs was only spot-checked (2 chains, first-model
  coordinates); the recipe always passes `-model 1`.
* Multi-chain (>2), identical-chain merging, gaps/missing residues, and non-standard
  residues were not tested. The helper scripts assume `molecule_*.itp` in chain order,
  standard `POPC`=12 beads and `molecule_i` counts of 1; a general backend should parse
  `protein.top` and the ITPs rather than hardcode these.
* The helper `make_system_top.py` hard-codes the 1AFO system title and the tested naming;
  parameterize it for the dashboard.
* PME was tested for 100 NVT steps and a 2-frame energy rerun only; no PME production or
  long-run validation. The PME pair-term decomposition caveat was verified only from the
  `gmx energy` menu (presence of global `Coul.-recip.`), not by comparing absolute PME and
  RF interaction energies.
* `mdrun -rerun` for large frames/large systems was not benchmarked; the 11-frame result is
  fast but scaling is an estimate. Checkpoint restart (`-cpi`), multi-rank MPI, and
  multi-GPU runs were not tested. Cancellation/timeout handling in the backend sketch is a
  design, not tested code.
* `insane -p` behavior (overwrite, `Protein 1`, `NA+`/`CL-`) is specific to insane 1.2.0 and
  this ITP release; a future version might change names. Other insane options
  (`-u/-l` asymmetry, `-fudge`, `-rand`, `-solr`, `-hole`, etc.) were not explored, and
  embedding reproducibility (random kicks) was not tested.
* The 1AFO PDB has 40 residues/chain although only 27 are in the HELIX records (72-98); both
  chains' full 40 residues were parameterised and simulated. Whether to trim the construct
  is a scientific choice, not part of this recipe.
* `gmx energy` `Err.Est.`/statistics semantics were not analysed deeply; sample SDs here are
  computed from the xvg values and are descriptive only. No block-averaging was performed.
* Forcefield files in the repo were verified identical to the reference directory at the
  time of testing; keep them in sync if either is updated.

## Appendix A: tested helper scripts

These are the exact scripts used (also in `/tmp/cg-scout/scripts/`). They are proof-specific;
the backend should generalize atom-count parsing and titles as noted in the text.

### A.1 `orient_protein.py`

```python
#!/usr/bin/env python3
"""Rotate a CG protein so its long (backbone) principal axis lies along +z.

Usage: orient_protein.py protein.pdb protein_oriented.pdb
Uses BB beads when present, writes PDB coordinates in Angstrom.
"""
import sys
import numpy as np

src, dst = sys.argv[1:3]
lines = open(src).read().splitlines()
atom_idx = [i for i, l in enumerate(lines) if l.startswith(("ATOM", "HETATM"))]
xyz = np.array([[float(l[30:38]), float(l[38:46]), float(l[46:54])] for l in (lines[i] for i in atom_idx)])
is_bb = np.array([lines[i][12:16].strip() == "BB" for i in atom_idx])
use = xyz[is_bb] if is_bb.sum() >= 3 else xyz
center = use.mean(axis=0)
evals, evecs = np.linalg.eigh((use - center).T @ (use - center))
e3 = evecs[:, -1]                       # largest variance = long axis
if e3[2] < 0:
    e3 = -e3
e1 = evecs[:, -2]
e1 -= (e1 @ e3) * e3
e1 /= np.linalg.norm(e1)
if e1[np.argmax(np.abs(e1))] < 0:
    e1 = -e1
e2 = np.cross(e3, e1)
R = np.vstack([e1, e2, e3])             # rows = new axes
new = (xyz - center) @ R.T

out = []
k = 0
for i, l in enumerate(lines):
    if i in set(atom_idx):
        x, y, z = new[k]
        out.append(l[:30] + f"{x:8.3f}{y:8.3f}{z:8.3f}" + l[54:])
        k += 1
    else:
        out.append(l)
open(dst, "w").write("\n".join(out) + "\n")
print(f"aligned {len(atom_idx)} atoms; used {is_bb.sum()} BB beads; principal-axis variance fraction {evals[-1]/evals.sum():.3f}")
```

### A.2 `make_system_top.py`

```python
#!/usr/bin/env python3
"""Assemble final topol.top from insane's top + martinize2 chain ITPs.

Usage: make_system_top.py insane.top topol.top molecule_0.itp molecule_1.itp ...
- insane lists the whole solute as "Protein 1": replace it with one moleculetype
  per chain (one entry each, as written by martinize2).
- M3 ion moleculetypes are named NA/CL, while insane writes NA+/CL-.
All force-field ITPs (nonbonded, ffbonded, lipid, solvent, ions) live in the
martini.itp wrapper, so the top only needs martini.itp + protein molecule ITPs.
"""
import sys
from pathlib import Path

insane_top, out_top, protein_itps = sys.argv[1], sys.argv[2], sys.argv[3:]
mols, in_mols = [], False
for line in Path(insane_top).read_text().splitlines():
    s = line.split(';')[0].strip()
    if s.lower() == '[ molecules ]':
        in_mols = True
        continue
    if in_mols and s:
        if s.startswith('['):
            in_mols = False
        else:
            name, count = s.split()[:2]
            mols.append((name, count))
final = []
for name, count in mols:
    if name == 'Protein':
        final.extend((Path(itp).stem, '1') for itp in protein_itps)
    elif name == 'NA+':
        final.append(('NA', count))
    elif name == 'CL-':
        final.append(('CL', count))
    else:
        final.append((name, count))

includes = ['martini.itp'] + [Path(p).name for p in protein_itps]
text = '\n'.join(f'#include "{inc}"' for inc in includes)
text += '\n\n[ system ]\n1AFO glycophorin A transmembrane dimer in POPC (Martini 3, insane)\n\n[ molecules ]\n'
text += '\n'.join(f'{n:<12} {c:>6}' for n, c in final) + '\n'
Path(out_top).write_text(text)
print(text)
```

### A.3 `fix_ion_names.py`

```python
#!/usr/bin/env python3
"""Rename insane's NA+/CL- residues in a .gro to the M3 ITP names (ION/NA, ION/CL).

Usage: fix_ion_names.py system.gro [system_fixed.gro]
GROMACS checks atom names between .gro and .top; M3 ion moleculetypes use
resname ION and atom names NA/CL while insane writes NA+/CL-.
"""
import sys
from pathlib import Path

src = Path(sys.argv[1])
dst = Path(sys.argv[2]) if len(sys.argv) > 2 else src
lines = src.read_text().splitlines()
out = []
for line in lines:
    if len(line) >= 20 and not line.startswith(';'):
        resname = line[5:10].strip()
        if resname in ('NA+', 'CL-'):
            line = line[:5] + f'{"ION":<5}' + f'{resname[:-1]:<5}' + line[15:]
    out.append(line)
dst.write_text('\n'.join(out) + '\n')
```

### A.4 `make_index.py`

```python
#!/usr/bin/env python3
"""Write index.ndx with per-chain protein groups from the topology files.

Usage (run in the run directory): make_index.py system.gro topol.top index.ndx
Groups: Protein_A.., Protein, Membrane (POPC), Solvent (W+NA+CL), Rest, System.
Assumes martinize2 chain ITPs molecule_*.itp and the standard M3 molecule sizes
(POPC=12 beads, W/NA/CL=1 bead).
"""
import re, sys
from pathlib import Path

gro, top, out = sys.argv[1:4]
natoms = int(Path(gro).read_text().splitlines()[1])
chain_counts, chain_atoms = [], {}
for itp in sorted(Path('.').glob('molecule_*.itp')):
    txt = itp.read_text()
    m = re.search(r'\[\s*atoms\s*\](.*?)(?=\n\s*\[)', txt, re.S)
    n = sum(1 for l in m.group(1).splitlines() if l.strip() and not l.strip().startswith(';'))
    chain_counts.append(n); chain_atoms[itp.stem] = n
mols, in_mols = [], False
for line in Path(top).read_text().splitlines():
    s = line.split(';')[0].strip()
    if s.lower() == '[ molecules ]':
        in_mols = True; continue
    if in_mols and s:
        if s.startswith('['): in_mols = False
        else:
            n, c = s.split()[:2]; mols.append((n, int(c)))
protein_atoms = sum(c * chain_atoms[n] for n, c in mols if n in chain_atoms)
groups = []
a = 1
for i, c in enumerate(chain_counts, 1):
    groups.append((f'Protein_{chr(64+i)}', list(range(a, a + c))))
    a += c
groups.append(('Protein', list(range(1, protein_atoms + 1))))
a = protein_atoms + 1
membrane, solvent = [], []
size = {'POPC': 12, 'W': 1, 'NA': 1, 'CL': 1}
for n, c in mols:
    if n in chain_atoms:
        continue
    rng = list(range(a, a + c * size[n]))
    (membrane if n == 'POPC' else solvent).extend(rng)
    a += c * size[n]
groups += [('Membrane', membrane), ('Solvent', solvent),
           ('Rest', list(range(1, protein_atoms + 1)) + membrane),
           ('System', list(range(1, natoms + 1)))]
with open(out, 'w') as fh:
    for name, atoms in groups:
        fh.write(f'[ {name} ]\n')
        for i in range(0, len(atoms), 15):
            fh.write(' '.join(str(x) for x in atoms[i:i+15]) + '\n')
print(f'wrote {out}: ' + ', '.join(f'{n}={len(a)}' for n, a in groups))
```

## Appendix B: exact prepared-run file tree (core files)

`/tmp/cg-scout/prepared/` after the run (scratch extras such as GROMACS step PDBs, a failed
GPU rerun log, `#em.log.1#`, and the `pme_test/` variant are omitted; the box test is in
`/tmp/cg-scout/box10/`):

```
prepared/
  input/1afo.pdb
  martinize2.log
  martini.itp
  molecule_0.itp  molecule_1.itp
  protein.top  protein.pdb  protein_oriented.pdb
  insane.log  insane.top
  system.gro  topol.top  index.ndx
  mdp/em.mdp  mdp/nvt.mdp  mdp/npt.mdp  mdp/prod.mdp  mdp/rerun.mdp
  em.tpr em.edr em.log em.gro em.trr
  grompp_em.log  grompp_nvt.log  grompp_npt.log  grompp_prod.log  grompp_rerun.log
  nvt.tpr nvt.edr nvt.log nvt.gro nvt.cpt nvt.xtc
  npt.tpr npt.edr npt.log npt.gro npt.cpt npt.xtc
  prod.tpr prod.edr prod.log prod.gro prod.cpt prod.xtc
  rerun.tpr rerun.edr rerun.log
  analysis/interaction.xvg
  analysis/nvt_thermo.xvg  analysis/npt_thermo.xvg  analysis/prod_thermo.xvg
  analysis/nvt_energy_stats.log  analysis/npt_energy_stats.log  analysis/prod_energy_stats.log
  energy_menu.txt  energy_select.log
```

Side tests (not part of the core tree): `/tmp/cg-scout/box10/` (10 x 10 x 12 nm embedding +
EM) and `/tmp/cg-scout/prepared/pme_test/` (100-step PME NVT + PME rerun),
`/tmp/cg-scout/test_*` (martinize2 SS/model checks), `/tmp/cg-scout/insaneA..D`
(orientation comparisons), and `/tmp/cg-scout/run/` (parameterisation-only checks).
