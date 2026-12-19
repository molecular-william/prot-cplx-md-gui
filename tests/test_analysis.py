import MDAnalysis as mda
import pytest

from prot_cplx.analysis import compute_contacts

META = {
    'chains': [
        {'id': 'A', 'original_id': 'A', 'n_residues': 2, 'residues': [
            {'number': 1, 'original': 101, 'icode': '', 'name': 'ALA'},
            {'number': 2, 'original': 102, 'icode': '', 'name': 'ALA'},
        ]},
        {'id': 'B', 'original_id': 'B', 'n_residues': 2, 'residues': [
            {'number': 1, 'original': 201, 'icode': '', 'name': 'ALA'},
            {'number': 2, 'original': 202, 'icode': '', 'name': 'ALA'},
        ]},
    ],
}

# (chain, resid, atom name, x, y, z) in nanometres.  Three native residue
# contacts are within 0.6 nm: A1-B1, A2-B1 and A2-B2.
ATOMS = [
    ('A', 1, 'BB', 0.0, 0.0, 0.0), ('A', 1, 'SC1', 0.2, 0.0, 0.0),
    ('A', 2, 'BB', 0.4, 0.0, 0.0), ('A', 2, 'SC1', 0.6, 0.0, 0.0),
    ('B', 1, 'BB', 0.4, 0.0, 0.0), ('B', 1, 'SC1', 0.6, 0.0, 0.0),
    ('B', 2, 'BB', 0.9, 0.0, 0.0), ('B', 2, 'SC1', 1.1, 0.0, 0.0),
]


def _pdb_line(serial, name, chain, resid, x, y, z):
    return (
        f'ATOM  {serial:5d} {name:<4s} ALA {chain}{resid:4d}    '
        f'{x * 10:8.3f}{y * 10:8.3f}{z * 10:8.3f}  1.00  0.00'
    )


def _gro_line(serial, resid, resname, name, x, y, z):
    return f'{resid:5d}{resname:<5.5s}{name:>5.5s}{serial:5d}{x:8.3f}{y:8.3f}{z:8.3f}'


def _synthetic_system(tmp_path, shifts=(0.0, 0.0, 20.0)):
    cg_lines = []
    for serial, (chain, resid, name, x, y, z) in enumerate(ATOMS, start=1):
        cg_lines.append(_pdb_line(serial, name, chain, resid, x, y, z))
    cg = tmp_path / 'protein_cg.pdb'
    cg.write_text('\n'.join(cg_lines + ['END']) + '\n')

    gro_lines = ['synthetic', f'{len(ATOMS) + 1:5d}']
    for serial, (chain, resid, name, x, y, z) in enumerate(ATOMS, start=1):
        gro_lines.append(_gro_line(serial, resid, 'ALA', name, x, y, z))
    gro_lines.append(_gro_line(len(ATOMS) + 1, 1, 'W', 'W', 5.0, 5.0, 5.0))
    gro_lines.append('  10.00000  10.00000  10.00000')
    gro = tmp_path / 'system.gro'
    gro.write_text('\n'.join(gro_lines) + '\n')

    universe = mda.Universe(str(gro))
    base = universe.atoms.positions.copy()
    xtc = tmp_path / 'prod.xtc'
    with mda.Writer(str(xtc), n_atoms=universe.atoms.n_atoms) as writer:
        for index, shift_angstrom in enumerate(shifts):
            positions = base.copy()
            positions[4:8, 0] += shift_angstrom
            universe.atoms.positions = positions
            universe.trajectory.ts.time = index * 10.0
            writer.write(universe)
    return cg, gro, xtc


def test_contacts_retention_hotspots_and_labels(tmp_path):
    cg, gro, xtc = _synthetic_system(tmp_path)
    result = compute_contacts(cg, gro, xtc, META)
    assert result['frames'] == 3
    assert result['trajectory_time_ps'] == [0.0, 10.0, 20.0]
    pair = result['pairs'][0]
    assert pair['native_contacts'] == 3
    assert pair['retention_timeseries'] == [1.0, 1.0, 0.0]
    assert pair['mean_retention'] == pytest.approx(0.6667)
    assert pair['final_retention'] == 0.0
    assert pair['total_contacts_timeseries'] == [3, 3, 0]
    assert pair['stability'] == 'retained'  # the documented heuristic uses the mean
    assert pair['native_contact_pairs']
    labels = {(row['a_label'], row['b_label']) for row in pair['observed_contact_pairs']}
    assert labels == {('A:101', 'B:201'), ('A:102', 'B:201'), ('A:102', 'B:202')}
    # Labels use the original PDB numbering, not the sequential CG numbering.
    hotspot_labels = {row['label'] for row in result['residues']}
    assert hotspot_labels == {'A:101', 'A:102', 'B:201', 'B:202'}
    top = result['residues'][0]
    assert top['label'] in {'A:102', 'B:201'}
    assert top['hotspot_score'] == pytest.approx(0.8889)
    assert result['verdict']['predicted_interfaces'] == 1
    assert result['verdict']['hotspot_residues'] == 4


def test_residues_with_all_contacts_lost_stay_in_the_table(tmp_path):
    cg, gro, xtc = _synthetic_system(tmp_path, shifts=(20.0, 20.0, 20.0))
    result = compute_contacts(cg, gro, xtc, META)
    pair = result['pairs'][0]
    assert pair['native_contacts'] == 3
    assert pair['mean_retention'] == 0.0
    assert pair['stability'] == 'lost'
    assert pair['retention_timeseries'] == [0.0, 0.0, 0.0]
    # Every residue of the predicted interface is still reported, with zero
    # contact frequency and zero partner contacts.
    assert len(result['residues']) == 4
    assert all(row['contact_frequency'] == 0.0 for row in result['residues'])
    assert all(row['native_contact_frequency'] == 0.0 for row in result['residues'])
    assert all(row['partners'] == [] for row in result['residues'])
    assert result['verdict']['hotspot_residues'] == 4


def test_cache_is_not_left_beside_the_trajectory(tmp_path):
    cg, gro, xtc = _synthetic_system(tmp_path)
    compute_contacts(cg, gro, xtc, META)
    assert not list(tmp_path.glob('*_offsets*'))
    assert not list(tmp_path.glob('.*_offsets*'))
