"""File-backed run and draft state for one local dashboard process.

Each run is one directory with a JSON manifest written atomically.  There is
no database to migrate and a run can be inspected with ordinary tools.  The
dashboard runs a single coordinator process; the in-process lock protects
Flask threads and the worker thread from interleaving manifest writes.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .config import AppConfig

RUN_ID = re.compile(r'^[a-f0-9]{12}$')
DRAFT_ID = re.compile(r'^[a-f0-9]{16}$')

STAGE_DEFS: tuple[tuple[str, str], ...] = (
    ('parameterize', 'Build CG model'),
    ('embed', 'Build membrane system'),
    ('minimize', 'Energy minimisation'),
    ('equilibrate', 'Equilibration'),
    ('production', 'Production MD'),
    ('analyse', 'Interface analysis'),
)
STAGE_NAMES = tuple(name for name, _ in STAGE_DEFS)
STAGE_LABELS = dict(STAGE_DEFS)

_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_LOCK = threading.Lock()


def _lock_for(config: AppConfig) -> threading.RLock:
    key = str(config.workspace)
    with _LOCKS_LOCK:
        return _LOCKS.setdefault(key, threading.RLock())


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def new_run_id() -> str:
    return uuid.uuid4().hex[:12]


def new_draft_id() -> str:
    return uuid.uuid4().hex[:16]


def initial_stages() -> list[dict[str, Any]]:
    return [
        {'name': name, 'label': label, 'status': 'pending', 'started_at': None,
         'finished_at': None, 'error': None, 'log': f'logs/{name}.log'}
        for name, label in STAGE_DEFS
    ]


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.{os.getpid()}.{threading.get_ident()}.tmp')
    temporary.write_text(text)
    os.replace(temporary, path)


def run_dir(config: AppConfig, run_id: str) -> Path:
    if not RUN_ID.match(run_id):
        raise ValueError('invalid run id')
    return config.runs_dir / run_id


def draft_dir(config: AppConfig, draft_id: str) -> Path:
    if not DRAFT_ID.match(draft_id):
        raise ValueError('invalid draft id')
    return config.drafts_dir / draft_id


def read_run(config: AppConfig, run_id: str) -> dict[str, Any] | None:
    try:
        path = run_dir(config, run_id) / 'run.json'
    except ValueError:
        return None
    if not path.is_file():
        return None
    with _lock_for(config):
        try:
            return json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            return None


def write_run(config: AppConfig, manifest: dict[str, Any]) -> None:
    path = run_dir(config, manifest['id']) / 'run.json'
    with _lock_for(config):
        _atomic_write(path, json.dumps(manifest, indent=2) + '\n')


def mutate_run(config: AppConfig, run_id: str, change: Callable[[dict[str, Any]], None]) -> dict[str, Any] | None:
    with _lock_for(config):
        manifest = read_run(config, run_id)
        if manifest is None:
            return None
        change(manifest)
        write_run(config, manifest)
        return manifest


def list_runs(config: AppConfig) -> list[dict[str, Any]]:
    if not config.runs_dir.is_dir():
        return []
    runs = []
    for path in config.runs_dir.glob('*/run.json'):
        with _lock_for(config):
            try:
                runs.append(json.loads(path.read_text()))
            except (OSError, json.JSONDecodeError):
                continue
    runs.sort(key=lambda item: item.get('created_at') or '', reverse=True)
    return runs


def create_run(
    config: AppConfig,
    *,
    name: str,
    settings: dict[str, Any],
    input_meta: dict[str, Any],
    input_pdb: Path,
    seed: int,
) -> dict[str, Any]:
    run_id = new_run_id()
    directory = run_dir(config, run_id)
    input_dir = directory / 'input'
    input_dir.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(input_pdb, input_dir / 'complex.pdb')
    _atomic_write(input_dir / 'meta.json', json.dumps(input_meta, indent=2) + '\n')
    chains = input_meta['chains']
    now = utcnow()
    manifest = {
        'id': run_id,
        'name': name,
        'status': 'queued',
        'created_at': now,
        'started_at': None,
        'finished_at': None,
        'error': None,
        'seed': seed,
        'settings': settings,
        'input': {
            'filename': input_meta.get('original_filename'),
            'structure': 'input/complex.pdb',
            'sha256': input_meta.get('clean_sha256'),
            'n_chains': len(chains),
            'chains': [
                {key: value for key, value in chain.items() if key != 'residues'}
                for chain in chains
            ],
            'membrane_chains': settings['membrane_chains'],
            'warnings': input_meta.get('warnings', []),
        },
        'stages': initial_stages(),
        'resolved_gpu_id': None,
        'tool_paths': {},
        'tool_versions': {},
        'cancel_requested': False,
    }
    write_run(config, manifest)
    return manifest


def read_draft(config: AppConfig, draft_id: str) -> dict[str, Any] | None:
    try:
        path = draft_dir(config, draft_id) / 'meta.json'
    except ValueError:
        return None
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def write_draft(config: AppConfig, draft_id: str, metadata: dict[str, Any]) -> None:
    directory = draft_dir(config, draft_id)
    _atomic_write(directory / 'meta.json', json.dumps(metadata, indent=2) + '\n')


def draft_pdb(config: AppConfig, draft_id: str) -> Path:
    return draft_dir(config, draft_id) / 'complex.pdb'


def write_draft_pdb(config: AppConfig, draft_id: str, text: str) -> None:
    directory = draft_dir(config, draft_id)
    directory.mkdir(parents=True, exist_ok=True)
    _atomic_write(directory / 'complex.pdb', text)


def recover_interrupted(config: AppConfig) -> list[str]:
    """Return running runs to the queue after a dashboard restart.

    A stage that was mid-flight is reset to pending.  Completed stages stay
    completed, so a restart resumes at the interrupted stage.
    """
    changed = []
    for manifest in list_runs(config):
        if manifest.get('status') not in {'running', 'queued'}:
            continue
        if manifest.get('status') == 'running':
            manifest['status'] = 'queued'
            manifest['started_at'] = manifest.get('started_at')
            manifest['error'] = None
            for stage in manifest.get('stages', []):
                if stage.get('status') == 'running':
                    stage['status'] = 'pending'
                    stage['started_at'] = None
                    stage['error'] = None
            write_run(config, manifest)
            changed.append(manifest['id'])
    return changed


def retry_run(config: AppConfig, run_id: str) -> dict[str, Any] | None:
    def change(manifest: dict[str, Any]) -> None:
        if manifest.get('status') not in {'failed', 'cancelled'}:
            raise ValueError('only a failed or cancelled run can be retried')
        for stage in manifest.get('stages', []):
            if stage.get('status') in {'failed', 'cancelled', 'running'}:
                stage['status'] = 'pending'
                stage['started_at'] = None
                stage['finished_at'] = None
                stage['error'] = None
        manifest['status'] = 'queued'
        manifest['finished_at'] = None
        manifest['error'] = None
        manifest['cancel_requested'] = False
    return mutate_run(config, run_id, change)


def cancel_run(config: AppConfig, run_id: str) -> dict[str, Any] | None:
    def change(manifest: dict[str, Any]) -> None:
        if manifest.get('status') not in {'queued', 'running'}:
            raise ValueError('only a queued or running run can be cancelled')
        manifest['cancel_requested'] = True
        if manifest.get('status') == 'queued':
            manifest['status'] = 'cancelled'
            manifest['finished_at'] = utcnow()
    return mutate_run(config, run_id, change)


def public_run(manifest: dict[str, Any]) -> dict[str, Any]:
    """The manifest without internal bookkeeping the browser does not need."""
    result = copy.deepcopy(manifest)
    result.pop('cancel_requested', None)
    return result
