"""Trajectory analyses: interface contacts, key residues and pair energies.

All coordinates are Angstroms because MDAnalysis normalises every file format
to Angstroms.  The contact cutoff is therefore 6.0 A (0.6 nm).  A "native"
contact is a residue-residue contact in the starting CG model, not a contact
in the last frame of equilibration.
"""
from __future__ import annotations

import csv
import json
import math
import os
import re
import tempfile
import warnings
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import MDAnalysis as mda
import numpy as np
from MDAnalysis.lib.distances import capped_distance

CUTOFF_ANGSTROM = 6.0
SOLVENT_RESNAMES = {'W', 'NA', 'CL'}
DEFINITIONS = {
    'native_contact': (
        'A residue-residue contact present in the starting coarse-grained structure: at least one '
        'CG bead from each residue is within 0.6 nm of the other chain.'
    ),
    'contact_retention': (
        'Fraction of the starting residue-residue contacts that are still in contact in a production '
        'frame, averaged over all production frames.'
    ),
    'contact_frequency': 'Fraction of production frames in which a residue contacts at least one residue of the partner chain.',
    'hotspot_score': 'Contact frequency multiplied by the mean number of distinct partner residues in contact.',
    'interaction_energy': (
        'Short-range Lennard-Jones plus Coulomb interaction between two chain groups from a GROMACS '
        'energy rerun, reported as mean +/- standard error over production frames. It is not a binding free energy.'
    ),
    'stability_labels': (
        'Heuristic labels for this scaffold: retained when mean native-contact retention is at least 0.5, '
        'mixed from 0.2 to 0.5, lost below 0.2. These are not statistical tests.'
    ),
}


def _chain_residue_label(chain_meta: dict[str, Any], local_index: int) -> str:
    residue = chain_meta['residues'][local_index]
    icode = residue.get('icode') or ''
    return f"{chain_meta['original_id']}:{residue['original']}{icode}"


def _chain_residue_name(chain_meta: dict[str, Any], local_index: int) -> str:
    return chain_meta['residues'][local_index]['name']


def _encode(i: np.ndarray, j: np.ndarray, n_partner: int) -> np.ndarray:
    return i.astype(np.int64) * int(n_partner) + j.astype(np.int64)


def _contact_pairs(coords_a: np.ndarray, coords_b: np.ndarray, *, box=None) -> np.ndarray:
    return capped_distance(
        coords_a, coords_b, max_cutoff=CUTOFF_ANGSTROM, return_distances=False, box=box,
    )


def compute_contacts(cg_pdb: Path, system_gro: Path, prod_xtc: Path, meta: dict[str, Any]) -> dict[str, Any]:
    """Compare every production frame with the starting CG interface."""
    chain_metas = meta['chains']
    chain_order = [chain['id'] for chain in chain_metas]
    chain_by_id = {chain['id']: chain for chain in chain_metas}
    n_residues = {chain['id']: int(chain['n_residues']) for chain in chain_metas}

    # MDAnalysis caches XTC frame offsets beside the trajectory it opens.
    # Open the trajectory through a temporary symlink so the run tree stays
    # immutable and the cache disappears with the temporary directory.
    scratch = tempfile.TemporaryDirectory(prefix='prot-cplx-analysis-')
    link = Path(scratch.name) / Path(prod_xtc).name
    os.symlink(Path(prod_xtc).resolve(), link)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        cg = mda.Universe(str(cg_pdb))
        trajectory = mda.Universe(str(system_gro), str(link))

    cg_indices: dict[str, np.ndarray] = {}
    bead_residue: dict[str, np.ndarray] = {}
    bead_counts: dict[str, int] = {}
    for chain in chain_metas:
        chain_id = chain['id']
        residues = [residue for residue in cg.residues if str(residue.atoms.chainIDs[0]) == chain_id]
        if len(residues) != n_residues[chain_id]:
            raise ValueError(
                f'CG structure chain {chain_id} has {len(residues)} residues; the cleaned input has {n_residues[chain_id]}'
            )
        atom_indices = np.concatenate([residue.atoms.indices for residue in residues]) if residues else np.array([], dtype=int)
        residues_for_beads = np.concatenate(
            [np.full(len(residue.atoms), index, dtype=int) for index, residue in enumerate(residues)]
        ) if residues else np.array([], dtype=int)
        cg_indices[chain_id] = atom_indices
        bead_residue[chain_id] = residues_for_beads
        bead_counts[chain_id] = len(atom_indices)

    protein_beads = sum(bead_counts.values())
    if len(trajectory.atoms) < protein_beads:
        raise ValueError('the production trajectory has fewer atoms than the CG protein')

    # Insane keeps the protein as the first block of atoms in chain order.
    system_slices: dict[str, np.ndarray] = {}
    cursor = 0
    for chain_id in chain_order:
        count = bead_counts[chain_id]
        system_slices[chain_id] = np.arange(cursor, cursor + count)
        cursor += count

    native_contacts: dict[tuple[str, str], set[int]] = {}
    pair_order: list[tuple[str, str]] = []
    for left_index, left in enumerate(chain_order):
        for right in chain_order[left_index + 1:]:
            pair_order.append((left, right))
            coords_left = cg.atoms[cg_indices[left]].positions
            coords_right = cg.atoms[cg_indices[right]].positions
            bead_pairs = _contact_pairs(coords_left, coords_right)
            if len(bead_pairs):
                left_res = bead_residue[left][bead_pairs[:, 0]]
                right_res = bead_residue[right][bead_pairs[:, 1]]
                encoded = _encode(left_res, right_res, n_residues[right])
                native_contacts[(left, right)] = set(int(value) for value in np.unique(encoded))
            else:
                native_contacts[(left, right)] = set()

    accumulators: dict[tuple[str, str], dict[str, Any]] = {}
    for left, right in pair_order:
        n_left = n_residues[left]
        n_right = n_residues[right]
        accumulators[(left, right)] = {
            'freq': Counter(),
            'retention': [],
            'total': [],
            'any_left': np.zeros(n_left, dtype=np.int64),
            'sum_left': np.zeros(n_left, dtype=np.int64),
            'any_right': np.zeros(n_right, dtype=np.int64),
            'sum_right': np.zeros(n_right, dtype=np.int64),
        }

    times: list[float] = []
    frames = 0
    for ts in trajectory.trajectory:
        frames += 1
        times.append(float(ts.time))
        coords = {chain_id: trajectory.atoms[system_slices[chain_id]].positions for chain_id in chain_order}
        box = trajectory.dimensions
        for left, right in pair_order:
            accumulator = accumulators[(left, right)]
            n_left = n_residues[left]
            n_right = n_residues[right]
            bead_pairs = _contact_pairs(coords[left], coords[right], box=box)
            if len(bead_pairs):
                left_res = bead_residue[left][bead_pairs[:, 0]]
                right_res = bead_residue[right][bead_pairs[:, 1]]
                encoded = np.unique(_encode(left_res, right_res, n_right))
            else:
                encoded = np.array([], dtype=np.int64)
            accumulator['freq'].update(int(value) for value in encoded)
            accumulator['total'].append(int(len(encoded)))
            native = native_contacts[(left, right)]
            if native:
                present = len(native.intersection(int(value) for value in encoded))
                accumulator['retention'].append(present / len(native))
            else:
                accumulator['retention'].append(None)
            if len(encoded):
                left_all = (encoded // n_right).astype(int)
                right_all = (encoded % n_right).astype(int)
                unique_left = np.unique(left_all)
                unique_right = np.unique(right_all)
                accumulator['any_left'][unique_left] += 1
                accumulator['any_right'][unique_right] += 1
                counts_left = np.bincount(left_all, minlength=n_left)
                counts_right = np.bincount(right_all, minlength=n_right)
                accumulator['sum_left'] += counts_left
                accumulator['sum_right'] += counts_right
    if frames == 0:
        raise ValueError('the production trajectory contains no frames')

    def stability(mean_retention: float | None, native_count: int) -> str:
        if native_count == 0 or mean_retention is None:
            return 'no predicted interface'
        if mean_retention >= 0.5:
            return 'retained'
        if mean_retention >= 0.2:
            return 'mixed'
        return 'lost'

    pairs_out: list[dict[str, Any]] = []
    residue_rows: list[dict[str, Any]] = []

    for left, right in pair_order:
        accumulator = accumulators[(left, right)]
        native = native_contacts[(left, right)]
        n_left = n_residues[left]
        n_right = n_residues[right]
        left_meta = chain_by_id[left]
        right_meta = chain_by_id[right]
        frequency = {int(encoded): count / frames for encoded, count in accumulator['freq'].items()}

        def pair_record(encoded: int) -> dict[str, Any]:
            left_res = encoded // n_right
            right_res = encoded % n_right
            return {
                'a': left_res + 1,
                'b': right_res + 1,
                'a_label': _chain_residue_label(left_meta, left_res),
                'b_label': _chain_residue_label(right_meta, right_res),
                'a_resname': _chain_residue_name(left_meta, left_res),
                'b_resname': _chain_residue_name(right_meta, right_res),
                'frequency': round(frequency.get(encoded, 0.0), 4),
                'native': encoded in native,
            }

        native_pairs = sorted(native)
        observed = sorted(
            encoded for encoded in frequency
            if encoded in native or frequency[encoded] >= 0.05
        )
        retention_values = [value for value in accumulator['retention'] if value is not None]
        mean_retention = round(float(np.mean(retention_values)), 4) if retention_values else None
        final_retention = round(float(retention_values[-1]), 4) if retention_values else None
        min_retention = round(float(min(retention_values)), 4) if retention_values else None
        interface_left = sorted({encoded // n_right for encoded in native})
        interface_right = sorted({encoded % n_right for encoded in native})

        # Per-residue rows for both sides of this chain pair.
        for side, partner, any_frames, partner_sums, n_side, n_partner in (
            (left, right, accumulator['any_left'], accumulator['sum_left'], n_left, n_right),
            (right, left, accumulator['any_right'], accumulator['sum_right'], n_right, n_left),
        ):
            side_meta = chain_by_id[side]
            partner_meta = chain_by_id[partner]
            adjacency: dict[int, list[tuple[int, float]]] = defaultdict(list)
            for encoded, count in accumulator['freq'].items():
                left_res = encoded // n_right
                right_res = encoded % n_right
                if side == left:
                    adjacency[left_res].append((right_res, count / frames))
                else:
                    adjacency[right_res].append((left_res, count / frames))
            native_by_side: dict[int, set[int]] = defaultdict(set)
            for encoded in native:
                left_res = encoded // n_right
                right_res = encoded % n_right
                if side == left:
                    native_by_side[left_res].add(right_res)
                else:
                    native_by_side[right_res].add(left_res)

            def pair_frequency(side_res: int, partner_res: int) -> float:
                if side == left:
                    return frequency.get(side_res * n_right + partner_res, 0.0)
                return frequency.get(partner_res * n_right + side_res, 0.0)

            for local_res in range(n_side):
                if any_frames[local_res] == 0 and local_res not in native_by_side:
                    continue
                native_partners = sorted(native_by_side.get(local_res, set()))
                native_freqs = [pair_frequency(local_res, partner_res) for partner_res in native_partners]
                native_contact_frequency = round(float(np.mean(native_freqs)), 4) if native_freqs else None
                contact_frequency = float(any_frames[local_res]) / frames
                mean_partners = float(partner_sums[local_res]) / frames
                partner_rows = sorted(
                    adjacency.get(local_res, []), key=lambda item: (-item[1], item[0])
                )[:10]
                residue_rows.append({
                    'chain': side,
                    'chain_original': side_meta['original_id'],
                    'resid': local_res + 1,
                    'label': _chain_residue_label(side_meta, local_res),
                    'resname': _chain_residue_name(side_meta, local_res),
                    'partner_chain': partner,
                    'partner_chain_original': partner_meta['original_id'],
                    'contact_frequency': round(contact_frequency, 4),
                    'mean_partner_residues': round(mean_partners, 4),
                    'native_contact_frequency': native_contact_frequency,
                    'native_partners': len(native_partners),
                    'hotspot_score': round(contact_frequency * mean_partners, 4),
                    'partners': [
                        {
                            'resid': partner_res + 1,
                            'label': _chain_residue_label(partner_meta, partner_res),
                            'resname': _chain_residue_name(partner_meta, partner_res),
                            'frequency': round(freq_value, 4),
                            'native': partner_res in native_by_side.get(local_res, set()),
                        }
                        for partner_res, freq_value in partner_rows
                    ],
                })

        pairs_out.append({
            'chain_a': left,
            'chain_b': right,
            'chain_a_original': left_meta['original_id'],
            'chain_b_original': right_meta['original_id'],
            'group_a': f'Protein_{left}',
            'group_b': f'Protein_{right}',
            'native_contacts': len(native),
            'mean_retention': mean_retention,
            'final_retention': final_retention,
            'min_retention': min_retention,
            'retention_timeseries': [round(value, 4) if value is not None else None for value in accumulator['retention']]
            if native else None,
            'total_contacts_timeseries': accumulator['total'],
            'mean_total_contacts': round(float(np.mean(accumulator['total'])), 3),
            'stability': stability(mean_retention, len(native)),
            'native_contact_pairs': [pair_record(encoded) for encoded in native_pairs],
            'observed_contact_pairs': [pair_record(encoded) for encoded in observed],
            'interface_residues_a': len(interface_left),
            'interface_residues_b': len(interface_right),
            'energy': None,
        })

    residue_rows.sort(key=lambda row: (-row['hotspot_score'], row['chain'], row['resid'], row['partner_chain']))
    predicted = [pair for pair in pairs_out if pair['native_contacts'] > 0]
    retentions = [pair['mean_retention'] for pair in predicted if pair['mean_retention'] is not None]
    verdict = {
        'predicted_interfaces': len(predicted),
        'retained': sum(pair['stability'] == 'retained' for pair in predicted),
        'mixed': sum(pair['stability'] == 'mixed' for pair in predicted),
        'lost': sum(pair['stability'] == 'lost' for pair in predicted),
        'mean_native_contact_retention': round(float(np.mean(retentions)), 4) if retentions else None,
        'hotspot_residues': sum(1 for row in residue_rows if row['native_contact_frequency'] is not None),
    }
    result = {
        'frames': frames,
        'trajectory_time_ps': times,
        'cutoff_nm': CUTOFF_ANGSTROM / 10.0,
        'pairs': pairs_out,
        'residues': residue_rows,
        'verdict': verdict,
    }
    try:
        trajectory.trajectory.close()
    except (AttributeError, OSError):
        pass
    scratch.cleanup()
    return result


def _stats(values: np.ndarray) -> tuple[float, float]:
    mean = float(np.mean(values))
    if len(values) < 2:
        return mean, 0.0
    sem = float(np.std(values, ddof=1) / math.sqrt(len(values)))
    return mean, sem


def parse_energy_xvg(path: Path, groups_by_chain: dict[str, str], chain_pairs: list[tuple[str, str]]) -> dict[tuple[str, str], dict[str, Any]]:
    """Read the xvg written by ``gmx energy`` for the selected pair terms."""
    legends: list[str] = []
    rows: list[list[float]] = []
    for line in Path(path).read_text().splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith('@'):
            match = re.match(r'@\s*s\d+\s+legend\s+"(.+)"', stripped)
            if match:
                legends.append(match.group(1))
            continue
        if stripped.startswith('#'):
            continue
        try:
            rows.append([float(value) for value in stripped.split()])
        except ValueError:
            continue
    if not rows:
        raise ValueError('the GROMACS energy output is empty')
    times = np.asarray([row[0] for row in rows], dtype=float)
    values = np.asarray([row[1:] for row in rows], dtype=float)
    if len(legends) != values.shape[1]:
        raise ValueError(
            f'energy file has {values.shape[1]} data columns but {len(legends)} legends; '
            'the selection could not be mapped safely'
        )
    columns: dict[tuple[str, frozenset[str]], int] = {}
    for index, legend in enumerate(legends):
        if not legend.startswith(('Coul-SR:', 'LJ-SR:')):
            continue
        kind, pair_text = legend.split(':', 1)
        groups = pair_text.split('-')
        if len(groups) != 2:
            continue
        columns[(kind, frozenset(groups))] = index

    energy: dict[tuple[str, str], dict[str, Any]] = {}
    for left, right in chain_pairs:
        group_a = groups_by_chain[left]
        group_b = groups_by_chain[right]
        pair_key = frozenset((group_a, group_b))
        coul_col = columns.get(('Coul-SR', pair_key))
        lj_col = columns.get(('LJ-SR', pair_key))
        if coul_col is None or lj_col is None:
            available = ', '.join(legends) or '(none)'
            raise ValueError(
                f'energy terms for {group_a} and {group_b} were not found in the GROMACS energy output '
                f'(available: {available})'
            )
        coul = values[:, coul_col]
        lj = values[:, lj_col]
        total = coul + lj
        total_mean, total_sem = _stats(total)
        coul_mean, _ = _stats(coul)
        lj_mean, _ = _stats(lj)
        energy[(left, right)] = {
            'time_ps': [round(float(value), 3) for value in times],
            'coul_timeseries': [round(float(value), 3) for value in coul],
            'lj_timeseries': [round(float(value), 3) for value in lj],
            'total_timeseries': [round(float(value), 3) for value in total],
            'mean_total_kj_mol': round(total_mean, 3),
            'sem_total_kj_mol': round(total_sem, 3),
            'mean_coul_kj_mol': round(coul_mean, 3),
            'mean_lj_kj_mol': round(lj_mean, 3),
            'n_frames': int(len(times)),
        }
    return energy


def write_outputs(analysis_dir: Path, summary: dict[str, Any]) -> None:
    analysis_dir.mkdir(parents=True, exist_ok=True)
    (analysis_dir / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    with (analysis_dir / 'interfaces.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow([
            'chain_a', 'chain_b', 'native_contacts', 'mean_retention', 'final_retention',
            'stability', 'interaction_mean_kj_mol', 'interaction_sem_kj_mol',
        ])
        for pair in summary['pairs']:
            energy = pair.get('energy') or {}
            writer.writerow([
                pair['chain_a'], pair['chain_b'], pair['native_contacts'], pair['mean_retention'],
                pair['final_retention'], pair['stability'], energy.get('mean_total_kj_mol'),
                energy.get('sem_total_kj_mol'),
            ])
    with (analysis_dir / 'hotspots.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow([
            'chain', 'chain_original', 'resid', 'label', 'resname', 'partner_chain',
            'partner_chain_original', 'contact_frequency', 'mean_partner_residues',
            'native_contact_frequency', 'native_partners', 'hotspot_score',
        ])
        for row in summary['residues']:
            writer.writerow([
                row['chain'], row['chain_original'], row['resid'], row['label'], row['resname'],
                row['partner_chain'], row['partner_chain_original'], row['contact_frequency'],
                row['mean_partner_residues'], row['native_contact_frequency'], row['native_partners'],
                row['hotspot_score'],
            ])
