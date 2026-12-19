import MDAnalysis as mda
import numpy as np
import pytest

from prot_cplx.analysis import parse_energy_xvg
from prot_cplx.pipeline import build_mdps, orient_cg_structure

SETTINGS = {
    'temperature_K': 310.0,
    'equilibration_ns': 1.0,
    'production_ns': 100.0,
}


def test_mdps_use_tested_martini_protocol():
    mdps = build_mdps(SETTINGS, ['A', 'B'], seed=42)
    assert set(mdps) == {'min.mdp', 'nvt.mdp', 'npt.mdp', 'prod.mdp', 'rerun.mdp'}
    assert 'nsteps                   = 5000000' in mdps['prod.mdp']
    assert 'nstxout-compressed       = 5000' in mdps['prod.mdp']
    assert 'energygrps               = Protein_A Protein_B' in mdps['rerun.mdp']
    assert 'energygrps' not in mdps['prod.mdp']
    assert 'define                   = -DPOSRES' in mdps['nvt.mdp']
    assert 'define                   = -DPOSRES' in mdps['npt.mdp']
    assert 'define                   = -DPOSRES' not in mdps['prod.mdp']
    assert 'refcoord_scaling         = com' in mdps['npt.mdp']
    assert 'nstpcouple' not in mdps['npt.mdp']
    assert 'tc-grps                  = Solvent Rest' in mdps['prod.mdp']
    assert 'pcoupl                   = c-rescale' in mdps['prod.mdp']
    assert 'coulombtype              = reaction-field' in mdps['prod.mdp']
    assert 'epsilon_r                = 15' in mdps['prod.mdp']
    assert 'gen_seed                 = 42' in mdps['nvt.mdp']
    assert 'nsteps                   = 5000' in mdps['min.mdp']


def test_stride_scales_with_short_production():
    mdps = build_mdps({**SETTINGS, 'production_ns': 0.1}, ['A', 'B'], seed=1)
    assert 'nsteps                   = 5000' in mdps['prod.mdp']
    assert 'nstxout-compressed       = 500' in mdps['prod.mdp']
    assert 'nstenergy                = 500' in mdps['prod.mdp']


def test_multi_chain_energy_groups_follow_chain_order():
    mdps = build_mdps(SETTINGS, ['A', 'B', 'C'], seed=1)
    assert 'energygrps               = Protein_A Protein_B Protein_C' in mdps['rerun.mdp']


def _pdb_line(serial, name, resname, chain, resid, x, y, z):
    return (
        f'ATOM  {serial:5d} {name:<4s} {resname:>3s} {chain}{resid:4d}    '
        f'{x:8.3f}{y:8.3f}{z:8.3f}  1.00  0.00'
    )


def _synthetic_cg(tmp_path):
    lines = []
    serial = 1
    # Two chains whose backbone beads form a long axis in x.
    for chain, offset in (('A', 0.0), ('B', 2.0)):
        for residue in (1, 2, 3):
            x = offset + (residue - 1) * 3.0
            lines.append(_pdb_line(serial, 'BB', 'ALA', chain, residue, x, 0.0, offset))
            serial += 1
            lines.append(_pdb_line(serial, 'SC1', 'ALA', chain, residue, x, 1.0, offset))
            serial += 1
    path = tmp_path / 'protein_cg.pdb'
    path.write_text('\n'.join(lines + ['END']) + '\n')
    return path


def test_auto_orientation_aligns_membrane_axis_to_z(tmp_path):
    source = _synthetic_cg(tmp_path)
    output = tmp_path / 'oriented.pdb'
    orient_cg_structure(source, output, ['A', 'B'], 'auto')
    universe = mda.Universe(str(output))
    bb = universe.select_atoms('name BB')
    coordinates = bb.positions - bb.positions.mean(axis=0)
    _, vectors = np.linalg.eigh(np.cov(coordinates.T))
    axis = vectors[:, np.argmax(np.linalg.eigh(np.cov(coordinates.T))[0])]
    assert abs(float(np.dot(axis, [0, 0, 1]))) > 0.99
    assert np.allclose(universe.atoms.positions.mean(axis=0), 0.0, atol=0.01)


def test_keep_orientation_returns_the_input(tmp_path):
    source = _synthetic_cg(tmp_path)
    assert orient_cg_structure(source, tmp_path / 'unused.pdb', ['A', 'B'], 'keep') == source
    assert not (tmp_path / 'unused.pdb').exists()


def _write_xvg(path, columns):
    lines = ['@    title "GROMACS Energies"', '@TYPE xy']
    for index, (label, _) in enumerate(columns):
        lines.append(f'@ s{index} legend "{label}"')
    for row_index in range(2):
        values = [str(row_index * 2.0)] + [str(column[row_index]) for _, column in columns]
        lines.append(' '.join(values))
    path.write_text('\n'.join(lines) + '\n')


def test_energy_xvg_parses_pair_terms_by_group_set(tmp_path):
    path = tmp_path / 'energy.xvg'
    _write_xvg(path, [
        ('Coul-SR:Protein_A-Protein_B', [2.0, 4.0]),
        ('LJ-SR:Protein_A-Protein_B', [-10.0, -20.0]),
    ])
    energy = parse_energy_xvg(path, {'A': 'Protein_A', 'B': 'Protein_B'}, [('A', 'B')])
    pair = energy[('A', 'B')]
    assert pair['mean_total_kj_mol'] == -12.0
    assert pair['sem_total_kj_mol'] == 4.0
    assert pair['mean_coul_kj_mol'] == 3.0
    assert pair['mean_lj_kj_mol'] == -15.0
    assert pair['n_frames'] == 2


def test_energy_xvg_refuses_missing_pair_terms(tmp_path):
    path = tmp_path / 'energy.xvg'
    _write_xvg(path, [('Coul-SR:Protein_A-Protein_B', [2.0, 4.0])])
    with pytest.raises(ValueError):
        parse_energy_xvg(path, {'A': 'Protein_A', 'B': 'Protein_B'}, [('A', 'B')])
