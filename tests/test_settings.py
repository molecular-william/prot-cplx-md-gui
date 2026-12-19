import pytest

from prot_cplx.settings import new_seed, parse_name, parse_run_settings

DEFAULTS = {
    'membrane_chains': ['A', 'B'],
    'box_xy_nm': 10.0,
    'box_z_nm': 12.0,
    'orientation': 'auto',
    'lipid': 'POPC',
    'salt_molar': 0.15,
    'temperature_K': 310.0,
    'equilibration_ns': 1.0,
    'production_ns': 100.0,
    'gpu_id': None,
}


def test_defaults_are_complete():
    settings = parse_run_settings({}, DEFAULTS, ['A', 'B'])
    assert settings['membrane_chains'] == ['A', 'B']
    assert settings['production_ns'] == 100.0
    assert settings['gpu_id'] is None


def test_payload_overrides_and_chain_order():
    settings = parse_run_settings(
        {'membrane_chains': ['B'], 'production_ns': 0.5, 'gpu_id': -1}, DEFAULTS, ['A', 'B', 'C'],
    )
    assert settings['membrane_chains'] == ['B']
    assert settings['production_ns'] == 0.5
    assert settings['gpu_id'] == -1


@pytest.mark.parametrize('payload, message', [
    ({'membrane_chains': []}, 'at least one chain'),
    ({'membrane_chains': ['Z']}, 'unknown chain'),
    ({'bogus': 1}, 'unknown setting'),
    ({'lipid': 'POPE'}, 'only POPC'),
    ({'orientation': 'sideways'}, 'orientation'),
    ({'box_xy_nm': 12.0, 'box_z_nm': 12.0}, 'larger than'),
    ({'production_ns': 0}, 'production_ns'),
    ({'production_ns': 5000}, 'production_ns'),
    ({'temperature_K': 500}, 'temperature_K'),
    ({'salt_molar': True}, 'salt_molar'),
    ({'equilibration_ns': 0}, 'equilibration_ns'),
    ({'gpu_id': 20}, 'gpu_id'),
])
def test_invalid_payload_is_refused(payload, message):
    with pytest.raises(ValueError, match=message):
        parse_run_settings(payload, DEFAULTS, ['A', 'B'])


def test_name_is_trimmed_and_limited():
    assert parse_name('  my complex  ') == 'my complex'
    with pytest.raises(ValueError, match='required'):
        parse_name('   ')
    with pytest.raises(ValueError, match='at most'):
        parse_name('x' * 121)
    with pytest.raises(ValueError, match='control'):
        parse_name('bad\nname')


def test_new_seed_is_in_gromacs_range():
    for _ in range(5):
        assert 0 < new_seed() < 2**31
