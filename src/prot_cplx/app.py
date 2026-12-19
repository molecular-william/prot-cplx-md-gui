"""Flask application for the Complex MD dashboard."""
from __future__ import annotations

import json
from pathlib import Path

from flask import (
    Flask,
    Response,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    url_for,
)
from werkzeug.exceptions import HTTPException

from . import store
from .config import AppConfig, load_config
from .settings import new_seed, parse_name, parse_run_settings
from .structure import MAX_STRUCTURE_BYTES, StructureError, example_bytes, inspect_structure
from .tools import readiness
from .worker import Runner

DOWNLOAD_KINDS = {
    'summary': ('analysis/summary.json', 'summary.json', 'application/json'),
    'interfaces': ('analysis/interfaces.csv', 'interfaces.csv', 'text/csv'),
    'hotspots': ('analysis/hotspots.csv', 'hotspots.csv', 'text/csv'),
}


def _api_error(message: str, status: int = 400):
    return jsonify({'error': message}), status


def _summary(config: AppConfig, run_id: str) -> dict | None:
    path = store.run_dir(config, run_id) / 'analysis' / 'summary.json'
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def _run_listing(manifest: dict) -> dict:
    keys = (
        'id', 'name', 'status', 'created_at', 'started_at', 'finished_at', 'error',
        'settings', 'input', 'result_summary', 'seed', 'resolved_gpu_id', 'tool_versions',
    )
    listing = {key: manifest.get(key) for key in keys if key in manifest}
    listing['stages'] = [
        {'name': stage.get('name'), 'label': stage.get('label'), 'status': stage.get('status')}
        for stage in manifest.get('stages', [])
    ]
    return listing


def create_app(config: AppConfig | None = None) -> Flask:
    selected = config or load_config()
    selected.workspace.mkdir(parents=True, exist_ok=True)
    app = Flask(
        __name__,
        template_folder=str(selected.templates),
        static_folder=str(selected.static),
        static_url_path='/static',
    )
    app.config.update(
        MAX_CONTENT_LENGTH=MAX_STRUCTURE_BYTES + 2 * 1024 * 1024,
        TEMPLATES_AUTO_RELOAD=True,
        JSON_SORT_KEYS=False,
    )
    runner = Runner(selected)
    app.extensions['prot_cplx_config'] = selected
    app.extensions['prot_cplx_runner'] = runner
    if selected.worker_enabled:
        runner.start()

    # -- pages ------------------------------------------------------------------------------------------------
    @app.get('/')
    def home():
        return redirect(url_for('runs_page'))

    @app.get('/runs')
    def runs_page():
        return render_template('runs.html', active='runs', page='runs')

    @app.get('/new')
    def new_page():
        return render_template('new.html', active='new', page='new')

    @app.get('/methods')
    def methods_page():
        return render_template('methods.html', active='methods', page='methods')

    @app.get('/runs/<run_id>')
    def run_page(run_id: str):
        manifest = store.read_run(selected, run_id)
        if manifest is None:
            abort(404)
        return render_template('run.html', active='runs', page='run', run_id=run_id)

    # -- readiness and structure inspection --------------------------------------------------------------------
    @app.get('/api/readiness')
    def api_readiness():
        return jsonify(readiness(selected))

    @app.post('/api/structures/inspect')
    def api_inspect():
        upload = request.files.get('structure')
        if upload is None:
            return _api_error('choose a PDB file to inspect')
        content = upload.read()
        try:
            result = inspect_structure(selected, upload.filename or 'complex.pdb', content)
        except StructureError as error:
            return _api_error(str(error))
        return jsonify(result)

    @app.post('/api/structures/example')
    def api_example():
        filename, content = example_bytes(selected)
        try:
            result = inspect_structure(selected, filename, content)
        except StructureError as error:
            return _api_error(str(error))
        return jsonify(result)

    # -- runs ---------------------------------------------------------------------------------------------------
    @app.get('/api/runs')
    def api_runs():
        manifests = [_run_listing(manifest) for manifest in store.list_runs(selected)]
        return jsonify({'runs': manifests})

    @app.post('/api/runs')
    def api_create_run():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return _api_error('send a JSON object')
        draft_id = payload.get('draft_id')
        if not isinstance(draft_id, str):
            return _api_error('draft_id is required')
        meta = store.read_draft(selected, draft_id)
        if meta is None:
            return _api_error('that inspected structure is no longer available; inspect it again', 404)
        chain_ids = [chain['id'] for chain in meta['chains']]
        settings_payload = payload.get('settings', {})
        if settings_payload is None:
            settings_payload = {}
        if not isinstance(settings_payload, dict):
            return _api_error('settings must be an object')
        settings_payload = dict(settings_payload)
        if 'membrane_chains' in payload:
            settings_payload['membrane_chains'] = payload['membrane_chains']
        try:
            settings = parse_run_settings(settings_payload, meta['defaults'], chain_ids)
            name_value = payload.get('name')
            name = parse_name(name_value) if name_value not in (None, '') else parse_name(Path(meta['original_filename']).stem)
        except ValueError as error:
            return _api_error(str(error))

        report = readiness(selected)
        if not report.get('ready'):
            return _api_error('the simulation tools are not ready: ' + str(report.get('issue') or 'unknown missing tool'))
        if settings['gpu_id'] is not None and settings['gpu_id'] >= 0:
            indices = {device['index'] for device in report.get('gpus', [])}
            if settings['gpu_id'] not in indices:
                return _api_error(f'GPU {settings["gpu_id"]} is not present (available: {sorted(indices) or "none"})')

        try:
            manifest = store.create_run(
                selected,
                name=name,
                settings=settings,
                input_meta=meta,
                input_pdb=store.draft_pdb(selected, draft_id),
                seed=new_seed(),
            )
        except (OSError, ValueError) as error:
            return _api_error(f'could not create the run: {error}', 500)
        return jsonify({'run': store.public_run(manifest)}), 201

    @app.get('/api/runs/<run_id>')
    def api_run(run_id: str):
        manifest = store.read_run(selected, run_id)
        if manifest is None:
            abort(404)
        public = store.public_run(manifest)
        public['results'] = _summary(selected, run_id)
        return jsonify({'run': public})

    @app.post('/api/runs/<run_id>/cancel')
    def api_cancel(run_id: str):
        try:
            manifest = runner.cancel(run_id)
        except ValueError as error:
            return _api_error(str(error), 409)
        if manifest is None:
            abort(404)
        return jsonify({'run': store.public_run(manifest)})

    @app.post('/api/runs/<run_id>/retry')
    def api_retry(run_id: str):
        try:
            manifest = runner.retry(run_id)
        except ValueError as error:
            return _api_error(str(error), 409)
        if manifest is None:
            abort(404)
        return jsonify({'run': store.public_run(manifest)})

    @app.get('/api/runs/<run_id>/log/<stage_name>')
    def api_log(run_id: str, stage_name: str):
        if stage_name not in store.STAGE_NAMES:
            abort(404)
        if store.read_run(selected, run_id) is None:
            abort(404)
        path = store.run_dir(selected, run_id) / 'logs' / f'{stage_name}.log'
        if not path.is_file():
            return _api_error('that stage has not written a log yet', 404)
        text = path.read_text(errors='replace')
        response = Response(text[-80_000:], mimetype='text/plain')
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get('/api/runs/<run_id>/download/<kind>')
    def api_download(run_id: str, kind: str):
        if kind not in DOWNLOAD_KINDS:
            abort(404)
        if store.read_run(selected, run_id) is None:
            abort(404)
        relative, download_name, mimetype = DOWNLOAD_KINDS[kind]
        path = store.run_dir(selected, run_id) / relative
        if not path.is_file():
            return _api_error('that result file does not exist yet', 404)
        return send_file(path, as_attachment=True, download_name=download_name, mimetype=mimetype)

    # -- errors -------------------------------------------------------------------------------------------------
    @app.errorhandler(ValueError)
    def invalid_value(error: ValueError):
        if request.path.startswith('/api/'):
            return _api_error(str(error))
        return Response(str(error), status=400, mimetype='text/plain')

    @app.errorhandler(HTTPException)
    def http_error(error: HTTPException):
        if request.path.startswith('/api/'):
            return _api_error(error.description or error.name, error.code or 500)
        if error.code == 404:
            return render_template('not_found.html', active='', page='not-found'), 404
        return error

    return app
