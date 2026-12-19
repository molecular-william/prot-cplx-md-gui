
import pytest

from prot_cplx.structure import StructureError, example_bytes, inspect_structure


@pytest.fixture
def example(config):
    filename, content = example_bytes(config)
    return filename, content


def test_example_is_accepted_and_renumbered(config, example):
    filename, content = example
    result = inspect_structure(config, filename, content)
    assert result['n_chains'] == 2
    assert [chain['id'] for chain in result['chains']] == ['A', 'B']
    assert [chain['n_residues'] for chain in result['chains']] == [40, 40]
    assert result['chains'][0]['tm_like'] is True
    assert result['defaults']['membrane_chains'] == ['A', 'B']
    assert result['has_interchain_contact'] is True
    assert result['total_residues'] == 80
    assert result['warnings'] == []
    # The original 1AFO numbering (62-101 per chain) is preserved in the map
    # even though the simulation PDB is renumbered 1-40.
    meta = (config.workspace / 'drafts' / result['draft_id'] / 'meta.json')
    assert meta.is_file()
    import json
    stored = json.loads(meta.read_text())
    assert stored['chains'][0]['residues'][0]['original'] == 62
    assert stored['chains'][0]['residues'][-1]['original'] == 101


def test_altloc_is_refused(config, example):
    filename, content = example
    lines = content.decode().splitlines()
    changed = False
    for index, line in enumerate(lines):
        if line.startswith('ATOM') and line[16] == ' ':
            lines[index] = line[:16] + 'B' + line[17:]
            changed = True
            break
    assert changed
    with pytest.raises(StructureError, match='alternate atom locations'):
        inspect_structure(config, filename, '\n'.join(lines).encode())


def test_single_chain_is_refused(config, example):
    filename, content = example
    lines = content.decode().splitlines()
    only_a = [line for line in lines if line.startswith('ATOM') and line[21] == 'A'] + ['END']
    with pytest.raises(StructureError, match='at least two protein chains'):
        inspect_structure(config, filename, '\n'.join(only_a).encode())


def test_modified_amino_acid_is_refused(config, example):
    filename, content = example
    lines = content.decode().splitlines()
    changed = False
    for index, line in enumerate(lines):
        if line.startswith('ATOM'):
            lines[index] = line[:17] + 'MSE' + line[20:]
            changed = True
            break
    assert changed
    with pytest.raises(StructureError, match='MSE'):
        inspect_structure(config, filename, '\n'.join(lines).encode())


def test_wrong_extension_is_refused(config, example):
    filename, content = example
    with pytest.raises(StructureError, match='PDB file'):
        inspect_structure(config, 'complex.cif', content)


def test_empty_upload_is_refused(config):
    with pytest.raises(StructureError, match='empty'):
        inspect_structure(config, 'complex.pdb', b'')


def test_ignored_ligand_is_reported(config, example):
    filename, content = example
    lines = content.decode().splitlines()
    insertion = 'HETATM 9999  C1  LIG Z 501       0.000   0.000   0.000  1.00  0.00           C'
    lines.insert(-1, insertion)
    result = inspect_structure(config, filename, '\n'.join(lines).encode())
    assert result['ignored_residues'].get('LIG') == 1
    assert any('LIG' in warning for warning in result['warnings'])
