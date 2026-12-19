import io
import json

import pytest

from prot_cplx import store
from prot_cplx.app import create_app
from prot_cplx.config import load_config

READY = {
    'ready': True,
    'issue': None,
    'gpus': [],
    'tools': {},
    'forcefield': {'missing': [], 'path': 'forcefields/martini3'},
    'python_packages': [],
    'python_packages_ok': True,
}


@pytest.fixture
def ready(monkeypatch):
    monkeypatch.setattr('prot_cplx.app.readiness', lambda config: dict(READY))


@pytest.fixture
def fresh_client(tmp_path):
    return create_app(load_config(workspace=tmp_path / 'workspace', worker=False)).test_client()


def _draft(client):
    response = client.post('/api/structures/example')
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def _create(client, *, gpu_id=-1):
    draft = _draft(client)
    payload = {
        'draft_id': draft['draft_id'],
        'name': 'example complex',
        'membrane_chains': ['A', 'B'],
        'settings': {
            'production_ns': 0.05,
            'equilibration_ns': 0.02,
            'box_xy_nm': 10.0,
            'box_z_nm': 12.0,
            'gpu_id': gpu_id,
        },
    }
    return client.post('/api/runs', json=payload)


def test_pages_render(fresh_client):
    assert fresh_client.get('/').status_code == 302
    assert fresh_client.get('/runs').status_code == 200
    assert b'All runs' in fresh_client.get('/runs').data
    assert b'Choose a predicted complex' in fresh_client.get('/new').data
    assert b'What this dashboard does' in fresh_client.get('/methods').data
    missing = fresh_client.get('/runs/deadbeef0000')
    assert missing.status_code == 404
    assert b'That page is not here' in missing.data


def test_inspect_rejects_a_non_pdb_upload(fresh_client):
    response = fresh_client.post(
        '/api/structures/inspect',
        data={'structure': (io.BytesIO(b'hello'), 'notes.txt')},
        content_type='multipart/form-data',
    )
    assert response.status_code == 400
    assert 'PDB file' in response.get_json()['error']


def test_create_list_detail_cancel_and_retry(fresh_client, ready, config):
    response = _create(fresh_client)
    assert response.status_code == 201, response.get_json()
    run = response.get_json()['run']
    assert run['status'] == 'queued'
    assert len(run['stages']) == 6
    assert (config.workspace / 'runs' / run['id'] / 'input' / 'complex.pdb').is_file()

    listing = fresh_client.get('/api/runs').get_json()['runs']
    assert [item['id'] for item in listing] == [run['id']]
    detail = fresh_client.get(f'/api/runs/{run["id"]}').get_json()['run']
    assert detail['results'] is None
    assert detail['settings']['membrane_chains'] == ['A', 'B']

    cancelled = fresh_client.post(f'/api/runs/{run["id"]}/cancel')
    assert cancelled.status_code == 200
    assert cancelled.get_json()['run']['status'] == 'cancelled'
    retried = fresh_client.post(f'/api/runs/{run["id"]}/retry')
    assert retried.status_code == 200
    assert retried.get_json()['run']['status'] == 'queued'
    assert fresh_client.post(f'/api/runs/{run["id"]}/cancel').status_code == 200


def test_create_rejects_bad_settings(fresh_client, ready):
    draft = _draft(fresh_client)

    def post(settings):
        return fresh_client.post('/api/runs', json={
            'draft_id': draft['draft_id'], 'name': 'bad', 'membrane_chains': ['A', 'B'], 'settings': settings,
        })

    assert post({'unknown': 1}).status_code == 400
    assert post({'production_ns': 0}).status_code == 400
    assert post({'gpu_id': 2}).status_code == 400
    no_membrane = fresh_client.post('/api/runs', json={
        'draft_id': draft['draft_id'], 'name': 'bad', 'membrane_chains': [], 'settings': {},
    })
    assert no_membrane.status_code == 400
    assert 'at least one chain' in no_membrane.get_json()['error']
    missing_draft = fresh_client.post('/api/runs', json={
        'draft_id': '0' * 16, 'name': 'bad', 'membrane_chains': ['A'], 'settings': {},
    })
    assert missing_draft.status_code == 404


def test_completed_run_serves_results_and_downloads(fresh_client, ready, config):
    run = _create(fresh_client).get_json()['run']
    run_id = run['id']
    directory = store.run_dir(config, run_id)
    manifest = store.read_run(config, run_id)
    manifest['status'] = 'completed'
    manifest['result_summary'] = {'predicted_interfaces': 1, 'retained': 1, 'mean_native_contact_retention': 0.8}
    store.write_run(config, manifest)
    (directory / 'analysis').mkdir()
    (directory / 'logs').mkdir()
    summary = {'frames': 10, 'pairs': [], 'residues': [], 'verdict': {'predicted_interfaces': 1}}
    (directory / 'analysis' / 'summary.json').write_text(json.dumps(summary))
    (directory / 'logs' / 'parameterize.log').write_text('command log\n')

    detail = fresh_client.get(f'/api/runs/{run_id}').get_json()['run']
    assert detail['results'] == summary
    assert fresh_client.get(f'/api/runs/{run_id}/download/summary').status_code == 200
    assert fresh_client.get(f'/api/runs/{run_id}/download/interfaces').status_code == 404
    log = fresh_client.get(f'/api/runs/{run_id}/log/parameterize')
    assert log.status_code == 200
    assert b'command log' in log.data
    assert fresh_client.get(f'/api/runs/{run_id}/log/bogus').status_code == 404

    # A finished run cannot be cancelled, and a completed run cannot be retried.
    assert fresh_client.post(f'/api/runs/{run_id}/cancel').status_code == 409
    assert fresh_client.post(f'/api/runs/{run_id}/retry').status_code == 409
