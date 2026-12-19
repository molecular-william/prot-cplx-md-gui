"""The Martini 3 / GROMACS stages behind a validation run.

The sequence is deliberately small and inspectable: parameterise each chain,
embed the complex in a POPC bilayer, minimise, equilibrate, run production,
then analyse.  Every stage runs commands without a shell, logs the exact
command line and stops at the first non-zero exit status.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import time
import warnings
from pathlib import Path
from typing import Any

import MDAnalysis as mda
import numpy as np

from . import analysis, store
from .config import AppConfig
from .tools import ToolSet

NTOMP = 4
NSTEPS_PER_NS = 50_000  # 20 fs integration step
DT_FS = 20
MARTINI_FILES = (
    'martini_v3.0.0.itp',
    'martini_v3.0.0_ffbonded_v2.itp',
    'martini_v3.0.0_phospholipids_PC_v2.itp',
    'martini_v3.0.0_solvents_v1.itp',
    'martini_v3.0.0_ions_v1.itp',
)
ION_ALIASES = {'NA+': 'NA', 'CL-': 'CL'}
SOLVENT_NAMES = {'W', 'NA', 'CL'}


class StageError(RuntimeError):
    """A stage command failed for a reason the researcher can act on."""


class Cancelled(RuntimeError):
    """The user cancelled the run."""


class Stage:
    """Command runner for one stage.  One log file accumulates every command."""

    def __init__(self, run_dir: Path, name: str, cancel_event: Any | None):
        self.run_dir = Path(run_dir)
        self.name = name
        self.cancel_event = cancel_event
        self.log_path = self.run_dir / 'logs' / f'{name}.log'
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.commands: list[dict[str, Any]] = []
        self.env = os.environ.copy()
        self.env['GMX_MAXBACKUP'] = '-1'

    def _log(self, text: str) -> None:
        with self.log_path.open('a') as stream:
            stream.write(text)
            if text and not text.endswith('\n'):
                stream.write('\n')

    def tail(self, limit: int = 2000) -> str:
        try:
            text = self.log_path.read_text(errors='replace')
        except OSError:
            return ''
        return text[-limit:]

    def _terminate(self, process: subprocess.Popen[str]) -> None:
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(process.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            process.wait()

    def run(self, command: list[str], *, cwd: Path | None = None, check: bool = True) -> int:
        record = {'command': list(command), 'exit_code': None}
        self.commands.append(record)
        directory = Path(cwd) if cwd else self.run_dir
        with self.log_path.open('a') as log:
            log.write('$ ' + shlex.join(command) + '\n')
            log.flush()
            process = subprocess.Popen(
                command, cwd=str(directory), stdout=log, stderr=subprocess.STDOUT,
                text=True, start_new_session=True, env=self.env,
            )
            while process.poll() is None:
                if self.cancel_event is not None and self.cancel_event.is_set():
                    self._terminate(process)
                    record['exit_code'] = process.returncode
                    raise Cancelled(self.name)
                time.sleep(0.2)
            record['exit_code'] = process.returncode
        if check and process.returncode != 0:
            raise StageError(
                f'{self.name}: command exited {process.returncode}: {shlex.join(command)}\n'
                f'--- tail of {self.log_path.name} ---\n{self.tail()}'
            )
        return int(process.returncode)

    def capture(self, command: list[str], *, input_text: str | None = None, check: bool = True,
                cwd: Path | None = None, timeout: float | None = None) -> subprocess.CompletedProcess[str]:
        record = {'command': list(command), 'exit_code': None}
        self.commands.append(record)
        directory = Path(cwd) if cwd else self.run_dir
        try:
            completed = subprocess.run(
                command, cwd=str(directory), input=input_text, text=True, capture_output=True,
                env=self.env, timeout=timeout, check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise StageError(f'{self.name}: command timed out: {shlex.join(command)}') from error
        record['exit_code'] = completed.returncode
        with self.log_path.open('a') as log:
            log.write('$ ' + shlex.join(command) + '\n')
            if input_text:
                log.write('<<< stdin\n' + input_text + '\n>>>\n')
            log.write(completed.stdout)
            log.write(completed.stderr)
            log.write(f'[exit {completed.returncode}]\n')
        if check and completed.returncode != 0:
            raise StageError(
                f'{self.name}: command exited {completed.returncode}: {shlex.join(command)}\n'
                f'--- tail of {self.log_path.name} ---\n{self.tail()}'
            )
        return completed


def _clean_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)


def _clean_prefix(directory: Path, prefix: str) -> None:
    if not directory.is_dir():
        return
    for path in directory.glob(prefix + '.*'):
        if path.is_file() or path.is_symlink():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)


def _remove_step_files(run_dir: Path) -> None:
    """Drop GROMACS LINCS debug PDBs written by minimisation/equilibration.

    Martini 3 keeps backbone bonds as constraints, so steepest descent can
    emit transient LINCS warnings even though it converges.  The debug files
    are large and not analysis inputs; production warnings are left in place.
    """
    for path in run_dir.glob('step*.pdb'):
        try:
            path.unlink()
        except OSError:
            pass


def _md_paths(run_dir: Path) -> dict[str, Path]:
    return {
        'run_dir': run_dir,
        'cg': run_dir / 'cg',
        'system': run_dir / 'system',
        'mdp': run_dir / 'mdp',
        'md': run_dir / 'md',
        'analysis': run_dir / 'analysis',
        'input': run_dir / 'input',
        'meta': run_dir / 'input' / 'meta.json',
    }


def _load_meta(run_dir: Path) -> dict[str, Any]:
    return json.loads((run_dir / 'input' / 'meta.json').read_text())


def _gromacs_args(gpu_id: int | None) -> list[str]:
    if gpu_id is not None and gpu_id >= 0:
        return ['-nb', 'gpu', '-gpu_id', str(gpu_id)]
    return ['-nb', 'cpu']


def _mdrun(ctx: Stage, gmx: str, prefix: str, gpu_id: int | None) -> None:
    ctx.run([gmx, 'mdrun', '-deffnm', prefix, *_gromacs_args(gpu_id), '-ntomp', str(NTOMP)])


def _forcefield_text(forcefield: Path) -> str:
    lines = [
        '; Martini 3 force-field bundle for this run (absolute paths into the bundled ITP release).',
        '; Order matters: nonbonded parameters, bonded #define macros, then molecule types.',
    ]
    missing = [name for name in MARTINI_FILES if not (forcefield / name).is_file()]
    if missing:
        raise StageError('Martini 3 force-field files are missing: ' + ', '.join(missing))
    for name in MARTINI_FILES:
        lines.append(f'#include "{(forcefield / name).as_posix()}"')
    return '\n'.join(lines) + '\n'


def _hash_forcefield(forcefield: Path) -> dict[str, str]:
    hashes = {}
    for name in MARTINI_FILES:
        path = forcefield / name
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def _parse_molecules(text: str) -> list[tuple[str, int]]:
    rows: list[tuple[str, int]] = []
    in_section = False
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(';'):
            continue
        if stripped.startswith('['):
            in_section = re.sub(r'\s+', '', stripped).lower() == '[molecules]'
            continue
        if not in_section:
            continue
        parts = stripped.split()
        if len(parts) < 2:
            continue
        try:
            count = int(parts[1])
        except ValueError:
            continue
        rows.append((parts[0], count))
    return rows


def _topology_head(text: str) -> list[str]:
    head: list[str] = []
    for line in text.splitlines():
        if line.strip().startswith('[') and re.sub(r'\s+', '', line.strip()).lower() == '[molecules]':
            break
        head.append(line)
    return head


def _normalise_insane_gro(path: Path) -> None:
    lines = path.read_text().splitlines()
    if len(lines) < 3:
        raise StageError('Insane wrote an unreadable coordinate file')
    for index in range(2, len(lines) - 1):
        line = lines[index]
        if len(line) < 20:
            continue
        residue = line[5:10].strip()
        if residue in ION_ALIASES:
            name = ION_ALIASES[residue]
            lines[index] = line[:5] + f'{name:<5}' + f'{name:>5}' + line[15:]
    path.write_text('\n'.join(lines) + '\n')


def _write_system_topology(run_dir: Path) -> list[tuple[str, int]]:
    paths = _md_paths(run_dir)
    cg_top = (paths['cg'] / 'topol.top').read_text()
    insane_top = (paths['system'] / 'insane.top').read_text()
    head = _topology_head(cg_top)
    protein_rows = _parse_molecules(cg_top)
    insane_rows = _parse_molecules(insane_top)
    rows = list(protein_rows)
    for name, count in insane_rows:
        if name == 'Protein':
            continue
        rows.append((ION_ALIASES.get(name, name), count))
    if not rows:
        raise StageError('no molecules were found after embedding the complex')
    for source in paths['cg'].glob('molecule_*.itp'):
        shutil.copyfile(source, paths['system'] / source.name)
    shutil.copyfile(paths['cg'] / 'martini.itp', paths['system'] / 'martini.itp')
    text = '\n'.join(head + ['', '[ molecules ]'] + [f'{name:<14} {count:8d}' for name, count in rows]) + '\n'
    (paths['system'] / 'topol.top').write_text(text)
    return rows


def _format_index_group(lines: list[str], name: str, indices: list[int]) -> None:
    lines.append(f'[ {name} ]')
    for start in range(0, len(indices), 15):
        lines.append(' '.join(str(value) for value in indices[start:start + 15]))


def _write_index(run_dir: Path, chain_counts: list[tuple[str, int]]) -> dict[str, Any]:
    paths = _md_paths(run_dir)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        universe = mda.Universe(str(paths['system'] / 'system.gro'))
    total_atoms = len(universe.atoms)
    protein_beads = sum(count for _, count in chain_counts)
    if total_atoms < protein_beads:
        raise StageError('the embedded system has fewer atoms than the CG protein')
    membrane_indices = [
        atom.index + 1 for atom in universe.atoms[protein_beads:]
        if str(atom.residue.resname).strip() not in SOLVENT_NAMES
    ]
    solvent_indices = [
        atom.index + 1 for atom in universe.atoms[protein_beads:]
        if str(atom.residue.resname).strip() in SOLVENT_NAMES
    ]
    if protein_beads + len(membrane_indices) + len(solvent_indices) != total_atoms:
        raise StageError('the embedded system contains atoms that could not be assigned to membrane or solvent')
    lines = ['; Groups used by the MDP files and the interaction-energy rerun.']
    cursor = 0
    for chain_id, count in chain_counts:
        _format_index_group(lines, f'Protein_{chain_id}', list(range(cursor + 1, cursor + count + 1)))
        cursor += count
    _format_index_group(lines, 'Protein', list(range(1, protein_beads + 1)))
    _format_index_group(lines, 'Membrane', membrane_indices)
    _format_index_group(lines, 'Solvent', solvent_indices)
    _format_index_group(lines, 'Rest', list(range(1, protein_beads + 1)) + membrane_indices)
    _format_index_group(lines, 'System', list(range(1, total_atoms + 1)))
    (paths['system'] / 'index.ndx').write_text('\n'.join(lines) + '\n')
    return {
        'atoms': total_atoms,
        'protein_beads': protein_beads,
        'membrane_atoms': len(membrane_indices),
        'solvent_atoms': len(solvent_indices),
        'groups': [f'Protein_{chain_id}' for chain_id, _ in chain_counts]
                  + ['Protein', 'Membrane', 'Solvent', 'Rest', 'System'],
    }


def _trajectory_stride(production_steps: int) -> int:
    return min(production_steps, max(500, int(round(production_steps / 1000 / 500)) * 500))


def build_mdps(settings: dict[str, Any], chain_ids: list[str], seed: int) -> dict[str, str]:
    """Return the five MDP files for one run.

    The settings follow the tested Martini 3 recipe in docs/research.  NVT and
    NPT keep backbone position restraints (`-DPOSRES`); production and the
    energy rerun release them.  NVT/NPT use the Solvent/Rest temperature groups
    created by the index builder.
    """
    temperature = float(settings['temperature_K'])
    total_equilibration_steps = max(200, round(float(settings['equilibration_ns']) * NSTEPS_PER_NS))
    nvt_steps = max(100, round(total_equilibration_steps * 0.2))
    npt_steps = max(100, total_equilibration_steps - nvt_steps)
    production_steps = max(500, round(float(settings['production_ns']) * NSTEPS_PER_NS))
    stride = _trajectory_stride(production_steps)
    energy_groups = ' '.join(f'Protein_{chain_id}' for chain_id in chain_ids)

    def base(*, nsteps: int, nstenergy: int = 1000, nstlog: int = 1000, compressed: int = 0,
             integrat: str = 'md', define: str | None = None) -> str:
        lines = [
            '; Martini 3 coarse-grained simulation generated by Complex MD.',
            f'integrator               = {integrat}',
            'tinit                    = 0.0',
            f'dt                       = {DT_FS / 1000:g}',
            f'nsteps                   = {nsteps}',
        ]
        if define:
            lines.append(f'define                   = {define}')
        lines += [
            '',
            'nstxout                  = 0',
            'nstvout                  = 0',
            'nstfout                  = 0',
            f'nstlog                   = {nstlog}',
            f'nstenergy                = {nstenergy}',
            f'nstxout-compressed       = {compressed}',
            'compressed-x-precision   = 100',
            '',
            'cutoff-scheme            = Verlet',
            'nstlist                  = 20',
            'nsttcouple               = 20',
            'rlist                    = 1.35',
            'verlet-buffer-tolerance  = -1',
            'pbc                      = xyz',
            '',
            'coulombtype              = reaction-field',
            'rcoulomb                 = 1.1',
            'epsilon_r                = 15',
            'epsilon_rf               = 0',
            'vdw_type                 = cutoff',
            'vdw-modifier             = Potential-shift-verlet',
            'rvdw                     = 1.1',
        ]
        return '\n'.join(lines) + '\n'

    def thermostat() -> list[str]:
        return [
            'tcoupl                   = v-rescale',
            'tc-grps                  = Solvent Rest',
            'tau_t                    = 1.0 1.0',
            f'ref_t                    = {temperature:g} {temperature:g}',
        ]

    def pressure() -> list[str]:
        return [
            'pcoupl                   = c-rescale',
            'pcoupltype               = semiisotropic',
            'tau_p                    = 4.0',
            'ref_p                    = 1.0 1.0',
            'compressibility          = 3e-4 3e-4',
        ]

    def motion(continuation: bool, gen_vel: bool) -> list[str]:
        lines = ['gen_vel                  = ' + ('yes' if gen_vel else 'no')]
        if gen_vel:
            lines += [f'gen_temp                 = {temperature:g}', f'gen_seed                 = {seed}']
        lines += [
            'continuation             = ' + ('yes' if continuation else 'no'),
            '',
            'constraints              = none',
            'constraint_algorithm     = Lincs',
            'lincs-order              = 8',
            'lincs-iter               = 2',
            'lincs-warnangle          = 90',
            '',
            'comm-mode                = Linear',
            'nstcomm                  = 100',
            'comm-grps                = Rest Solvent',
        ]
        return lines

    mdps: dict[str, str] = {}
    mdps['min.mdp'] = (
        '; Steepest-descent energy minimisation.\n'
        'integrator               = steep\n'
        'emtol                    = 1000.0\n'
        'emstep                   = 0.01\n'
        'nsteps                   = 5000\n'
        'nstlog                   = 100\n'
        'nstenergy                = 100\n'
        'nstxout                  = 0\n'
        'nstvout                  = 0\n'
        'nstfout                  = 0\n'
        'cutoff-scheme            = Verlet\n'
        'nstlist                  = 20\n'
        'rlist                    = 1.35\n'
        'verlet-buffer-tolerance  = -1\n'
        'pbc                      = xyz\n'
        'coulombtype              = reaction-field\n'
        'rcoulomb                 = 1.1\n'
        'epsilon_r                = 15\n'
        'epsilon_rf               = 0\n'
        'vdw_type                 = cutoff\n'
        'vdw-modifier             = Potential-shift-verlet\n'
        'rvdw                     = 1.1\n'
    )
    mdps['nvt.mdp'] = (
        base(nsteps=nvt_steps, nstenergy=1000, nstlog=1000, compressed=1000, define='-DPOSRES')
        + '\n' + '\n'.join(thermostat()) + '\n\n' + '\n'.join(motion(continuation=False, gen_vel=True)) + '\n'
    )
    mdps['npt.mdp'] = (
        base(nsteps=npt_steps, nstenergy=1000, nstlog=1000, compressed=1000, define='-DPOSRES')
        + '\nrefcoord_scaling         = com\n'
        + '\n' + '\n'.join(thermostat()) + '\n\n' + '\n'.join(pressure()) + '\n\n'
        + '\n'.join(motion(continuation=True, gen_vel=False)) + '\n'
    )
    mdps['prod.mdp'] = (
        base(nsteps=production_steps, nstenergy=stride, nstlog=stride, compressed=stride)
        + '\n' + '\n'.join(thermostat()) + '\n\n' + '\n'.join(pressure()) + '\n\n'
        + '\n'.join(motion(continuation=True, gen_vel=False)) + '\n'
    )
    mdps['rerun.mdp'] = (
        base(nsteps=production_steps, nstenergy=stride, nstlog=stride, compressed=0)
        + '\n' + '\n'.join(thermostat()) + '\n\n' + '\n'.join(pressure()) + '\n\n'
        + '\n'.join(motion(continuation=True, gen_vel=False)) + '\n\n'
        + f'energygrps               = {energy_groups}\n'
    )
    return mdps


def _chain_counts_from_cg(cg_pdb: Path, meta: dict[str, Any]) -> list[tuple[str, int]]:
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        universe = mda.Universe(str(cg_pdb))
    result = []
    for chain in meta['chains']:
        chain_id = chain['id']
        residues = [residue for residue in universe.residues if str(residue.atoms.chainIDs[0]) == chain_id]
        if len(residues) != int(chain['n_residues']):
            raise StageError(
                f'Martinize produced {len(residues)} residues for chain {chain_id}; expected {chain["n_residues"]}'
            )
        beads = sum(len(residue.atoms) for residue in residues)
        result.append((chain_id, beads))
    return result


def orient_cg_structure(cg_pdb: Path, output_pdb: Path, membrane_chain_ids: list[str], orientation: str) -> Path:
    """Rotate the CG complex so the selected membrane chains' long axis is z.

    The principal axis of the selected chains' backbone beads is aligned to the
    z axis.  Insane's own ``-orient`` flag rotates about the hydrophobic centre
    and did not upright the tested dimer, so this deterministic PCA step runs
    before embedding.  The whole complex (including partner chains) is rotated
    together and centred at the origin.
    """
    if orientation == 'keep':
        return cg_pdb
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        universe = mda.Universe(str(cg_pdb))
    selected_chains = set(membrane_chain_ids)
    backbone = [
        atom for atom in universe.atoms
        if str(atom.chainID) in selected_chains and str(atom.name).strip() == 'BB'
    ]
    if not backbone:
        backbone = [atom for atom in universe.atoms if str(atom.chainID) in selected_chains]
    if not backbone:
        raise StageError('no atoms were found for the selected membrane chains; cannot auto-orient')
    coordinates = np.asarray([atom.position for atom in backbone], dtype=float)
    centre = coordinates.mean(axis=0)
    covariance = np.cov((coordinates - centre).T)
    eigenvalues, eigenvectors = np.linalg.eigh(covariance)
    axis = np.asarray(eigenvectors[:, int(np.argmax(eigenvalues))], dtype=float)
    axis /= np.linalg.norm(axis)
    if axis[2] < 0:
        axis = -axis
    target = np.array([0.0, 0.0, 1.0])
    cross = np.cross(axis, target)
    sine = float(np.linalg.norm(cross))
    cosine = float(np.dot(axis, target))
    if sine < 1e-8:
        rotation = np.eye(3)
    else:
        skew = np.array([[0.0, -cross[2], cross[1]], [cross[2], 0.0, -cross[0]], [-cross[1], cross[0], 0.0]])
        rotation = np.eye(3) + skew + skew @ skew * ((1.0 - cosine) / (sine * sine))
    positions = universe.atoms.positions
    protein_centre = positions.mean(axis=0)
    transformed = (positions - protein_centre) @ rotation.T
    universe.atoms.positions = transformed
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        universe.atoms.write(str(output_pdb))
    return output_pdb


def stage_parameterize(config: AppConfig, manifest: dict[str, Any], tools: ToolSet, ctx: Stage) -> dict[str, Any]:
    paths = _md_paths(ctx.run_dir)
    meta = _load_meta(ctx.run_dir)
    _clean_dir(paths['cg'])
    # Martinize writes molecule_*.itp beside its working directory, not beside
    # the -o path, so run it inside cg/ to keep every topology file together.
    ctx.run([
        tools.martinize2.path, '-f', '../input/complex.pdb', '-model', '1', '-ignh',
        '-o', 'topol.top', '-x', 'protein_cg.pdb',
        '-ff', 'martini3001', '-dssp', '-elastic', '-ef', '500', '-el', '0.5', '-eu', '0.9', '-p', 'backbone',
    ], cwd=paths['cg'])
    top = paths['cg'] / 'topol.top'
    cg_pdb = paths['cg'] / 'protein_cg.pdb'
    if not top.is_file() or not cg_pdb.is_file():
        raise StageError('Martinize did not produce the CG topology and structure')
    (paths['cg'] / 'martini.itp').write_text(_forcefield_text(config.forcefield))
    counts = _chain_counts_from_cg(cg_pdb, meta)
    return {
        'cg': {
            'protein_beads': sum(count for _, count in counts),
            'chains': [{'id': chain_id, 'beads': count} for chain_id, count in counts],
        },
        'forcefield': {
            'name': 'Martini 3',
            'path': str(config.forcefield),
            'files_sha256': _hash_forcefield(config.forcefield),
        },
        'tool_paths': {
            'gromacs': tools.gromacs.path,
            'martinize2': tools.martinize2.path,
            'insane': tools.insane.path,
        },
        'tool_versions': {
            'gromacs': tools.gromacs.version,
            'martinize2': tools.martinize2.version,
            'insane': tools.insane.version,
        },
    }


def stage_embed(config: AppConfig, manifest: dict[str, Any], tools: ToolSet, ctx: Stage) -> dict[str, Any]:
    paths = _md_paths(ctx.run_dir)
    settings = manifest['settings']
    _clean_dir(paths['system'])
    _clean_dir(paths['mdp'])
    oriented_pdb = orient_cg_structure(
        paths['cg'] / 'protein_cg.pdb',
        paths['cg'] / 'protein_oriented.pdb',
        list(settings['membrane_chains']),
        settings['orientation'],
    )
    command = [
        tools.insane.path, '-f', str(oriented_pdb.relative_to(ctx.run_dir)),
        '-o', 'system/system.gro', '-p', 'system/insane.top',
        '-x', f'{float(settings["box_xy_nm"]):.3f}', '-y', f'{float(settings["box_xy_nm"]):.3f}',
        '-z', f'{float(settings["box_z_nm"]):.3f}', '-l', 'POPC', '-sol', 'W',
        '-salt', f'{float(settings["salt_molar"]):.3f}', '-charge', 'auto', '-pbc', 'rectangular', '-center',
    ]
    ctx.run(command)
    gro = paths['system'] / 'system.gro'
    if not gro.is_file():
        raise StageError('Insane did not produce system/system.gro')
    _normalise_insane_gro(gro)
    _write_system_topology(ctx.run_dir)
    cg_info = manifest.get('cg') or {}
    count_rows = [(chain['id'], int(chain['beads'])) for chain in cg_info.get('chains', [])]
    if not count_rows:
        raise StageError('the CG chain sizes are missing; the parameterisation stage must run first')
    index_info = _write_index(ctx.run_dir, count_rows)
    chain_ids = [chain_id for chain_id, _ in count_rows]
    mdps = build_mdps(settings, chain_ids, int(manifest['seed']))
    for name, text in mdps.items():
        (paths['mdp'] / name).write_text(text)
    return {
        'system': {
            'atoms': index_info['atoms'],
            'protein_beads': index_info['protein_beads'],
            'membrane_atoms': index_info['membrane_atoms'],
            'solvent_atoms': index_info['solvent_atoms'],
            'groups': index_info['groups'],
            'box_nm': [float(settings['box_xy_nm']), float(settings['box_xy_nm']), float(settings['box_z_nm'])],
            'lipid': settings['lipid'],
            'salt_molar': settings['salt_molar'],
        },
        'protocol': {
            'dt_fs': DT_FS,
            'equilibration_ns': settings['equilibration_ns'],
            'production_ns': settings['production_ns'],
            'trajectory_stride_steps': _trajectory_stride(max(500, round(settings['production_ns'] * NSTEPS_PER_NS))),
        },
    }


def stage_minimize(config: AppConfig, manifest: dict[str, Any], tools: ToolSet, ctx: Stage) -> dict[str, Any]:
    paths = _md_paths(ctx.run_dir)
    paths['md'].mkdir(parents=True, exist_ok=True)
    _clean_prefix(paths['md'], 'min')
    gmx = tools.gromacs.path
    ctx.run([
        gmx, 'grompp', '-f', 'mdp/min.mdp', '-c', 'system/system.gro', '-p', 'system/topol.top',
        '-n', 'system/index.ndx', '-o', 'md/min.tpr', '-po', 'md/min_out.mdp',
    ])
    ctx.run([gmx, 'mdrun', '-deffnm', 'md/min', '-nb', 'cpu', '-ntomp', str(NTOMP)])
    if not (paths['md'] / 'min.gro').is_file():
        raise StageError('minimisation did not produce md/min.gro')
    _remove_step_files(ctx.run_dir)
    return {}


def stage_equilibrate(config: AppConfig, manifest: dict[str, Any], tools: ToolSet, ctx: Stage) -> dict[str, Any]:
    paths = _md_paths(ctx.run_dir)
    paths['md'].mkdir(parents=True, exist_ok=True)
    _clean_prefix(paths['md'], 'nvt')
    _clean_prefix(paths['md'], 'npt')
    gmx = tools.gromacs.path
    gpu_id = manifest.get('resolved_gpu_id')
    ctx.run([
        gmx, 'grompp', '-f', 'mdp/nvt.mdp', '-c', 'md/min.gro', '-r', 'md/min.gro', '-p', 'system/topol.top',
        '-n', 'system/index.ndx', '-o', 'md/nvt.tpr', '-po', 'md/nvt_out.mdp',
    ])
    _mdrun(ctx, gmx, 'md/nvt', gpu_id)
    ctx.run([
        gmx, 'grompp', '-f', 'mdp/npt.mdp', '-c', 'md/nvt.gro', '-r', 'md/min.gro', '-t', 'md/nvt.cpt', '-p', 'system/topol.top',
        '-n', 'system/index.ndx', '-o', 'md/npt.tpr', '-po', 'md/npt_out.mdp',
    ])
    _mdrun(ctx, gmx, 'md/npt', gpu_id)
    if not (paths['md'] / 'npt.gro').is_file():
        raise StageError('equilibration did not produce md/npt.gro')
    _remove_step_files(ctx.run_dir)
    return {}


def stage_production(config: AppConfig, manifest: dict[str, Any], tools: ToolSet, ctx: Stage) -> dict[str, Any]:
    paths = _md_paths(ctx.run_dir)
    paths['md'].mkdir(parents=True, exist_ok=True)
    _clean_prefix(paths['md'], 'prod')
    gmx = tools.gromacs.path
    ctx.run([
        gmx, 'grompp', '-f', 'mdp/prod.mdp', '-c', 'md/npt.gro', '-t', 'md/npt.cpt', '-p', 'system/topol.top',
        '-n', 'system/index.ndx', '-o', 'md/prod.tpr', '-po', 'md/prod_out.mdp',
    ])
    _mdrun(ctx, gmx, 'md/prod', manifest.get('resolved_gpu_id'))
    if not (paths['md'] / 'prod.xtc').is_file():
        raise StageError('production did not produce md/prod.xtc')
    production_log = paths['md'] / 'prod.log'
    if production_log.is_file() and 'LINCS WARNING' in production_log.read_text(errors='replace'):
        raise StageError(
            'production MD reported LINCS warnings; the trajectory is not used for validation. '
            'Open md/prod.log and the production stage log to inspect the unstable step.'
        )
    return {}


def stage_analyse(config: AppConfig, manifest: dict[str, Any], tools: ToolSet, ctx: Stage) -> dict[str, Any]:
    paths = _md_paths(ctx.run_dir)
    if paths['analysis'].exists():
        shutil.rmtree(paths['analysis'])
    paths['analysis'].mkdir(parents=True, exist_ok=True)
    _clean_prefix(paths['md'], 'rerun')
    meta = _load_meta(ctx.run_dir)
    chain_ids = [chain['id'] for chain in meta['chains']]
    chain_pairs = [(left, chain_ids[right_index]) for left_index, left in enumerate(chain_ids) for right_index in range(left_index + 1, len(chain_ids))]
    groups_by_chain = {chain_id: f'Protein_{chain_id}' for chain_id in chain_ids}
    gmx = tools.gromacs.path
    ctx.run([
        gmx, 'grompp', '-f', 'mdp/rerun.mdp', '-c', 'md/prod.gro', '-t', 'md/prod.cpt', '-p', 'system/topol.top',
        '-n', 'system/index.ndx', '-o', 'md/rerun.tpr', '-po', 'md/rerun_out.mdp',
    ])
    ctx.run([
        gmx, 'mdrun', '-s', 'md/rerun.tpr', '-rerun', 'md/prod.xtc', '-deffnm', 'md/rerun',
        '-nb', 'cpu', '-ntomp', str(NTOMP),
    ])
    selection_terms: list[str] = []
    for left, right in chain_pairs:
        group_a = groups_by_chain[left]
        group_b = groups_by_chain[right]
        selection_terms.append(f'Coul-SR:{group_a}-{group_b}')
        selection_terms.append(f'LJ-SR:{group_a}-{group_b}')
    selection_input = '\n'.join(selection_terms) + '\n0\n'
    xvg = paths['analysis'] / 'interaction.xvg'
    ctx.capture([gmx, 'energy', '-f', 'md/rerun.edr', '-o', 'analysis/interaction.xvg'], input_text=selection_input)

    energy = analysis.parse_energy_xvg(xvg, groups_by_chain, chain_pairs)
    contacts = analysis.compute_contacts(
        paths['cg'] / 'protein_cg.pdb', paths['system'] / 'system.gro', paths['md'] / 'prod.xtc', meta,
    )
    for pair in contacts['pairs']:
        pair['energy'] = energy[(pair['chain_a'], pair['chain_b'])]

    settings = manifest['settings']
    summary = {
        'generated_at': store.utcnow(),
        'run_id': manifest['id'],
        'name': manifest['name'],
        'resolution': 'coarse-grained',
        'forcefield': 'Martini 3',
        'protocol': {
            'forcefield': 'Martini 3',
            'lipid': settings['lipid'],
            'temperature_K': settings['temperature_K'],
            'salt_molar': settings['salt_molar'],
            'orientation': settings['orientation'],
            'equilibration_ns': settings['equilibration_ns'],
            'production_ns': settings['production_ns'],
            'dt_fs': DT_FS,
            'gpu_id': manifest.get('resolved_gpu_id'),
            'seed': manifest.get('seed'),
            'replicas': 1,
            'pressure_coupling': 'c-rescale semiisotropic',
            'electrostatics': 'reaction-field, epsilon_r=15, cutoff 1.1 nm',
        },
        'frames': contacts['frames'],
        'trajectory_time_ps': contacts['trajectory_time_ps'],
        'cutoff_nm': contacts['cutoff_nm'],
        'pairs': contacts['pairs'],
        'residues': contacts['residues'],
        'verdict': contacts['verdict'],
        'definitions': analysis.DEFINITIONS,
        'notes': [
            'This is one coarse-grained trajectory on a POPC bilayer; it is a stability signal, not a binding measurement.',
            'Martini 3 can over-aggregate protein surfaces, and elastic networks restrain intra-chain flexibility. '
            'A predicted interface may look more stable than it would in all-atom MD.',
            'Interaction energies are short-range pairwise energies and exclude entropy, solvation and long-range effects; '
            'compare them relatively, not against experimental binding free energies.',
            'The stability labels use a documented heuristic (mean native-contact retention >= 0.5, 0.2-0.5, < 0.2).',
        ],
    }
    analysis.write_outputs(paths['analysis'], summary)
    predicted = [pair for pair in contacts['pairs'] if pair['native_contacts'] > 0]
    with_energy = predicted or contacts['pairs']
    best = min(with_energy, key=lambda pair: (pair.get('energy') or {}).get('mean_total_kj_mol', float('inf'))) if with_energy else None
    result_summary = {
        'predicted_interfaces': contacts['verdict']['predicted_interfaces'],
        'retained': contacts['verdict']['retained'],
        'mixed': contacts['verdict']['mixed'],
        'lost': contacts['verdict']['lost'],
        'mean_native_contact_retention': contacts['verdict']['mean_native_contact_retention'],
        'hotspot_residues': contacts['verdict']['hotspot_residues'],
        'best_energy': None if best is None else {
            'chain_a': best['chain_a'],
            'chain_b': best['chain_b'],
            'mean_total_kj_mol': (best.get('energy') or {}).get('mean_total_kj_mol'),
            'sem_total_kj_mol': (best.get('energy') or {}).get('sem_total_kj_mol'),
        },
    }
    return {'result_summary': result_summary}


STAGE_FUNCTIONS = {
    'parameterize': stage_parameterize,
    'embed': stage_embed,
    'minimize': stage_minimize,
    'equilibrate': stage_equilibrate,
    'production': stage_production,
    'analyse': stage_analyse,
}
