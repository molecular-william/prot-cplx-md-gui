"""Structure intake, chain discovery and conservative PDB cleaning.

A predicted complex is a set of protein chains.  This module accepts the 20
standard amino acids, uses the first MODEL of a PDB file, and rewrites the
chains with stable single-character IDs and per-chain residue numbers.  The
simulation tools renumber the coarse-grained residues the same way, so the
dashboard can translate a CG residue back to the original author numbering.

Anything outside that contract is reported rather than guessed at: alternate
locations and non-standard amino acids are refused; waters, ions and ligands
are ignored and listed in a warning.
"""
from __future__ import annotations

import hashlib
import math
import warnings
from collections import Counter
from pathlib import Path
from typing import Any

import MDAnalysis as mda
import numpy as np
from MDAnalysis.lib.distances import capped_distance

from . import store
from .config import AppConfig

MAX_STRUCTURE_BYTES = 20 * 1024 * 1024
STANDARD_AA = (
    'ALA', 'ARG', 'ASN', 'ASP', 'CYS', 'GLN', 'GLU', 'GLY', 'HIS', 'ILE',
    'LEU', 'LYS', 'MET', 'PHE', 'PRO', 'SER', 'THR', 'TRP', 'TYR', 'VAL',
)
STANDARD_AA_SET = set(STANDARD_AA)
ONE_LETTER = {
    'ALA': 'A', 'ARG': 'R', 'ASN': 'N', 'ASP': 'D', 'CYS': 'C', 'GLN': 'Q',
    'GLU': 'E', 'GLY': 'G', 'HIS': 'H', 'ILE': 'I', 'LEU': 'L', 'LYS': 'K',
    'MET': 'M', 'PHE': 'F', 'PRO': 'P', 'SER': 'S', 'THR': 'T', 'TRP': 'W',
    'TYR': 'Y', 'VAL': 'V',
}
# Kyte-Doolittle hydropathy, used only as a hint for which chain the reader
# probably wants to place in the membrane.  The reader always decides.
HYDROPATHY = {
    'I': 4.5, 'V': 4.2, 'L': 3.8, 'F': 2.8, 'C': 2.5, 'M': 1.9, 'A': 1.8,
    'G': -0.4, 'T': -0.7, 'S': -0.8, 'W': -0.9, 'Y': -1.3, 'P': -1.6,
    'H': -3.2, 'E': -3.5, 'Q': -3.5, 'D': -3.5, 'N': -3.5, 'K': -3.9, 'R': -4.5,
}
NUCLEIC_ACID = {'DA', 'DT', 'DG', 'DC', 'A', 'U', 'G', 'C', 'DU', 'T', 'I', 'ADE', 'CYT', 'GUA', 'THY', 'URA'}
# Modified amino acids that would silently become chain gaps if ignored.
UNSUPPORTED_AA = {
    'MSE', 'SEP', 'TPO', 'PTR', 'CSO', 'KCX', 'MLY', 'M3L', 'HYP', 'PCA', 'FME',
    'SEC', 'PYL', 'HID', 'HIE', 'HIP', 'HSD', 'HSE', 'HSP', 'CYX', 'ASH', 'GLH', 'LYN',
}
WATER = {'HOH', 'WAT', 'TIP', 'TIP3', 'H2O', 'SOL', 'DOD'}
ION_NAMES = {
    'NA', 'NA+', 'CL', 'CL-', 'K', 'K+', 'MG', 'MG2+', 'CA', 'CA2+', 'ZN', 'ZN2+',
    'FE', 'FE2+', 'FE3+', 'MN', 'MN2+', 'CU', 'CU+', 'CU2+', 'SO4', 'PO4', 'ACT', 'EDO', 'GOL',
}
CHAIN_LABELS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789'
WINDOW = 19
TM_THRESHOLD = 1.6
INTERCHAIN_CUTOFF_ANGSTROM = 6.0


class StructureError(ValueError):
    """The uploaded structure does not meet the input contract."""


def _clean_resname(name: str) -> str:
    return name.strip().upper()


def _first_model(text: str) -> tuple[str, int]:
    lines = text.splitlines()
    model_starts = [index for index, line in enumerate(lines) if line.startswith('MODEL')]
    if not model_starts:
        return text, 1
    first = model_starts[0]
    end = len(lines)
    for index in range(first + 1, len(lines)):
        if lines[index].startswith('ENDMDL'):
            end = index
            break
    header = lines[:first]
    body = lines[first + 1:end]
    return '\n'.join(header + body + ['END']) + '\n', len(model_starts)


def _chain_key(residue: Any) -> str:
    atoms = residue.atoms
    chain = str(atoms.chainIDs[0]).strip() if len(atoms) else ''
    if chain:
        return chain
    segment = str(atoms.segids[0]).strip() if len(atoms) else ''
    return segment


def _choose_labels(keys: list[str]) -> dict[str, str]:
    if len(keys) > len(CHAIN_LABELS):
        raise StructureError(f'the structure has {len(keys)} protein chains; this scaffold supports at most {len(CHAIN_LABELS)}')
    simple = all(len(key) == 1 and key.isalnum() for key in keys)
    if simple and len(set(keys)) == len(keys):
        return {key: key for key in keys}
    return {key: CHAIN_LABELS[index] for index, key in enumerate(keys)}


def _tm_score(sequence: str) -> float | None:
    values = [HYDROPATHY.get(residue, 0.0) for residue in sequence]
    if len(values) < WINDOW:
        return None
    means = [
        sum(values[start:start + WINDOW]) / WINDOW
        for start in range(len(values) - WINDOW + 1)
    ]
    return round(max(means), 2)


def _bfactor_mean(residues: list[Any]) -> float | None:
    try:
        values = []
        for residue in residues:
            calphas = residue.atoms.select_atoms('name CA')
            atoms = calphas if len(calphas) else residue.atoms
            values.extend(float(value) for value in atoms.tempfactors)
        if not values:
            return None
        if max(values) <= 0:
            return None
        return round(sum(values) / len(values), 1)
    except (AttributeError, TypeError, ValueError):
        return None


def _close_chain_pairs(chains: list[dict[str, Any]], protein_atoms: Any) -> list[list[str]]:
    heavy = protein_atoms.select_atoms('not name H*')
    positions = heavy.positions
    atom_labels = np.asarray([str(atom.chainID) for atom in heavy])
    pairs = []
    for left_index, left in enumerate(chains):
        for right in chains[left_index + 1:]:
            left_positions = positions[atom_labels == left['id']]
            right_positions = positions[atom_labels == right['id']]
            if not len(left_positions) or not len(right_positions):
                continue
            found = capped_distance(
                left_positions, right_positions,
                max_cutoff=INTERCHAIN_CUTOFF_ANGSTROM, return_distances=False,
            )
            if len(found):
                pairs.append([left['id'], right['id']])
    return pairs


def inspect_structure(config: AppConfig, filename: str, content: bytes) -> dict[str, Any]:
    """Validate one uploaded PDB and write a draft plus its metadata."""
    display_name = Path(filename or 'complex.pdb').name
    if not display_name.lower().endswith(('.pdb', '.ent')):
        raise StructureError('upload a PDB file (.pdb or .ent); mmCIF is not supported yet')
    if not content:
        raise StructureError('the uploaded file is empty')
    if len(content) > MAX_STRUCTURE_BYTES:
        raise StructureError(f'the uploaded file is larger than {MAX_STRUCTURE_BYTES // (1024 * 1024)} MB')
    if b'\x00' in content:
        raise StructureError('the uploaded file contains binary data, not PDB text')
    text = content.decode('utf-8', errors='replace')
    source_sha256 = hashlib.sha256(content).hexdigest()

    draft_id = store.new_draft_id()
    directory = store.draft_dir(config, draft_id)
    directory.mkdir(parents=True, exist_ok=False)
    model_text, models_in_file = _first_model(text)
    raw_path = directory / 'raw.pdb'
    raw_path.write_text(model_text)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            universe = mda.Universe(str(raw_path))
    except Exception as error:  # MDAnalysis raises several parsing exceptions
        raise StructureError(f'the file could not be read as a PDB: {error}') from error
    if len(universe.atoms) == 0:
        raise StructureError('the PDB contains no atoms')

    alternate = sorted({str(value) for value in getattr(universe.atoms, 'altLocs', []) if str(value).strip()})
    if alternate:
        raise StructureError(
            'alternate atom locations are not supported (found ' + ', '.join(alternate)
            + '); keep one conformer, as in an AlphaFold model, before uploading'
        )

    residue_names = Counter(_clean_resname(residue.resname) for residue in universe.residues)
    nucleic = sorted(name for name in residue_names if name in NUCLEIC_ACID)
    if nucleic:
        raise StructureError(
            'nucleic-acid residues are not supported in this protein-complex scaffold: ' + ', '.join(nucleic)
        )
    unsupported = sorted(name for name in residue_names if name in UNSUPPORTED_AA)
    if unsupported:
        raise StructureError(
            'non-standard amino-acid residues are not supported: ' + ', '.join(unsupported)
            + '; convert them to the 20 standard residues before uploading'
        )

    ignored = Counter({name: count for name, count in residue_names.items() if name not in STANDARD_AA_SET})
    protein_residues = [residue for residue in universe.residues if _clean_resname(residue.resname) in STANDARD_AA_SET]
    if not protein_residues:
        raise StructureError('no standard amino-acid residues were found')

    keys: list[str] = []
    for residue in protein_residues:
        key = _chain_key(residue)
        if key not in keys:
            keys.append(key)
    if len(keys) < 2:
        raise StructureError('a protein complex needs at least two protein chains')
    labels_for_key = _choose_labels(keys)

    chains: list[dict[str, Any]] = []
    ordered_atom_indices: list[int] = []
    new_chain_ids: list[str] = []
    warnings_list: list[str] = []
    if models_in_file > 1:
        warnings_list.append(f'The file contains {models_in_file} models; only the first model is used.')

    for key in keys:
        label = labels_for_key[key]
        chain_residues = [residue for residue in protein_residues if _chain_key(residue) == key]
        sequence_parts = []
        residue_rows = []
        chain_atom_indices = []
        for number, residue in enumerate(chain_residues, start=1):
            old_name = _clean_resname(residue.resname)
            sequence_parts.append(ONE_LETTER[old_name])
            original_resid = int(residue.resid)
            icode = str(residue.icode or '').strip()
            residue_rows.append({
                'number': number,
                'original': original_resid,
                'icode': icode,
                'name': old_name,
            })
            residue.resid = number
            residue.icode = ''
            for atom in residue.atoms:
                chain_atom_indices.append(atom.index)
                ordered_atom_indices.append(atom.index)
                new_chain_ids.append(label)
        sequence = ''.join(sequence_parts)
        tm_score = _tm_score(sequence)
        chains.append({
            'id': label,
            'original_id': key if key else '(blank)',
            'n_residues': len(chain_residues),
            'sequence': sequence,
            'tm_score': tm_score,
            'tm_like': tm_score is not None and tm_score >= TM_THRESHOLD,
            'mean_bfactor': _bfactor_mean(chain_residues),
            'residues': residue_rows,
        })

    if len(ignored):
        listed = ', '.join(f'{name} x{count}' for name, count in ignored.most_common(8))
        other = sum(ignored.values()) - sum(count for _, count in ignored.most_common(8))
        suffix = f', and {other} more' if other > 0 else ''
        warnings_list.append(f'Ignored non-protein residues: {listed}{suffix}.')
    if not any(chain['tm_like'] for chain in chains):
        warnings_list.append(
            'No chain had a strongly hydrophobic 19-residue window. The membrane-embedded chain(s) '
            'must be chosen manually; this hint is not a transmembrane predictor.'
        )

    ordered_indices = np.asarray(ordered_atom_indices, dtype=int)
    protein_atoms = universe.atoms[ordered_indices]
    try:
        protein_atoms.chainIDs = np.asarray(new_chain_ids, dtype=object)
    except (AttributeError, ValueError) as error:
        raise StructureError(f'could not assign clean chain identifiers: {error}') from error

    close_pairs = _close_chain_pairs(chains, protein_atoms)
    if not close_pairs:
        warnings_list.append(
            'No two protein chains come within 0.6 nm of each other in the starting model. '
            'The simulation cannot be expected to create a new interface from separated chains.'
        )

    clean_path = directory / 'complex.pdb'
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        protein_atoms.write(str(clean_path), reindex=True)
    if not clean_path.is_file() or clean_path.stat().st_size == 0:
        raise StructureError('the cleaned PDB could not be written')
    clean_text = clean_path.read_text()
    try:
        raw_path.unlink()
    except OSError:
        pass

    spans = []
    positions = protein_atoms.positions
    for axis in range(3):
        spans.append(float(positions[:, axis].max() - positions[:, axis].min()))
    longest_nm = max(spans) / 10.0
    box_xy = max(9.0, math.ceil((longest_nm + 4.0) * 2) / 2)
    box_z = max(12.0, math.ceil((longest_nm + 6.0) * 2) / 2)

    defaults = {
        'membrane_chains': [chain['id'] for chain in chains if chain['tm_like']],
        'box_xy_nm': round(box_xy, 1),
        'box_z_nm': round(box_z, 1),
        'orientation': 'auto',
        'lipid': 'POPC',
        'salt_molar': 0.15,
        'temperature_K': 310.0,
        'equilibration_ns': 1.0,
        'production_ns': 100.0,
        'gpu_id': None,
    }
    metadata = {
        'draft_id': draft_id,
        'original_filename': display_name,
        'source_sha256': source_sha256,
        'clean_sha256': hashlib.sha256(clean_text.encode()).hexdigest(),
        'models_in_file': models_in_file,
        'ignored_residues': dict(ignored),
        'warnings': warnings_list,
        'chains': chains,
        'defaults': defaults,
        'close_chain_pairs': close_pairs,
        'has_interchain_contact': bool(close_pairs),
    }
    store.write_draft(config, draft_id, metadata)
    public_chains = [
        {key: value for key, value in chain.items() if key != 'residues'}
        for chain in chains
    ]
    return {
        'draft_id': draft_id,
        'filename': display_name,
        'n_chains': len(chains),
        'chains': public_chains,
        'warnings': warnings_list,
        'close_chain_pairs': close_pairs,
        'has_interchain_contact': bool(close_pairs),
        'defaults': defaults,
        'models_in_file': models_in_file,
        'ignored_residues': dict(ignored),
        'total_residues': sum(chain['n_residues'] for chain in chains),
    }


def example_bytes(config: AppConfig) -> tuple[str, bytes]:
    path = config.examples / 'glycophorin_A_dimer.pdb'
    if not path.is_file():
        raise StructureError('the bundled example structure is missing')
    return path.name, path.read_bytes()


def residue_label(chain_id: str, original_resid: int, icode: str = '', original_chain: str | None = None) -> str:
    prefix = original_chain or chain_id
    return f'{prefix}:{original_resid}{icode or ""}'
