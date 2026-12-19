"""The single background coordinator for queued validation runs.

One dashboard process owns one runner thread.  It starts queued runs oldest
first, executes stages in order, records each stage's commands and logs, and
stops at the first failed stage.  Completed stages survive a process restart,
so a recovered run resumes at the stage that was interrupted.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

from . import store
from .config import AppConfig
from .pipeline import STAGE_FUNCTIONS, Cancelled, Stage, StageError
from .tools import gpu_devices, resolve_tools

LOGGER = logging.getLogger('prot_cplx.worker')


def _ensure_logger(config: AppConfig) -> None:
    if LOGGER.handlers:
        return
    log_dir = config.workspace / 'logs'
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(log_dir / 'worker.log')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)


class Runner:
    def __init__(self, config: AppConfig):
        self.config = config
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._events: dict[str, threading.Event] = {}
        self._events_lock = threading.Lock()
        self._started = False
        _ensure_logger(config)

    # -- lifecycle ------------------------------------------------------------------------------------------
    def start(self) -> None:
        if self._started:
            return
        self._started = True
        changed = store.recover_interrupted(self.config)
        if changed:
            LOGGER.info('requeued interrupted runs: %s', ', '.join(changed))
        self._thread = threading.Thread(target=self._loop, name='complex-md-worker', daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _event(self, run_id: str) -> threading.Event:
        with self._events_lock:
            return self._events.setdefault(run_id, threading.Event())

    def _forget(self, run_id: str) -> None:
        with self._events_lock:
            self._events.pop(run_id, None)

    def cancel(self, run_id: str) -> dict[str, Any] | None:
        manifest = store.read_run(self.config, run_id)
        if manifest is None:
            return None
        status = manifest.get('status')
        if status == 'queued':
            self._event(run_id).set()
            return store.cancel_run(self.config, run_id)
        if status == 'running':
            self._event(run_id).set()
            return store.mutate_run(
                self.config, run_id,
                lambda item: item.__setitem__('cancel_requested', True),
            )
        raise ValueError('only a queued or running run can be cancelled')

    def retry(self, run_id: str) -> dict[str, Any] | None:
        self._forget(run_id)
        return store.retry_run(self.config, run_id)

    # -- queue ----------------------------------------------------------------------------------------------
    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                queued = [item for item in store.list_runs(self.config) if item.get('status') == 'queued']
                if queued:
                    self._execute(queued[-1]['id'])
                    continue
            except Exception:  # keep the coordinator alive; the traceback is in the worker log
                LOGGER.exception('worker loop error')
            self._stop.wait(0.5)

    def _execute(self, run_id: str) -> None:
        manifest = store.read_run(self.config, run_id)
        if manifest is None or manifest.get('status') != 'queued':
            return
        event = self._event(run_id)
        if manifest.get('cancel_requested') or event.is_set():
            store.cancel_run(self.config, run_id)
            self._forget(run_id)
            return
        tools = resolve_tools(self.config)
        if not tools.ready:
            missing = [name for name, tool in (('gromacs', tools.gromacs), ('martinize2', tools.martinize2), ('insane', tools.insane)) if not tool.available]
            if tools.forcefield_missing:
                missing.append('Martini 3 force-field files')
            self._finish(manifest, 'failed', 'Cannot start: missing ' + ', '.join(missing))
            self._forget(run_id)
            return
        manifest['status'] = 'running'
        manifest['started_at'] = manifest.get('started_at') or store.utcnow()
        manifest['error'] = None
        manifest['finished_at'] = None
        manifest['tool_paths'] = {
            'gromacs': tools.gromacs.path, 'martinize2': tools.martinize2.path, 'insane': tools.insane.path,
        }
        manifest['tool_versions'] = {
            'gromacs': tools.gromacs.version, 'martinize2': tools.martinize2.version, 'insane': tools.insane.version,
        }
        try:
            manifest['resolved_gpu_id'] = self._resolve_gpu(manifest)
        except StageError as error:
            self._finish(manifest, 'failed', str(error))
            self._forget(run_id)
            return
        finally:
            store.write_run(self.config, manifest)

        for stage in manifest.get('stages', []):
            if stage.get('status') == 'completed':
                continue
            if event.is_set() or manifest.get('cancel_requested'):
                self._finish(manifest, 'cancelled', 'Cancelled by user.')
                self._forget(run_id)
                return
            if stage.get('status') in {'failed', 'cancelled', 'running'}:
                stage['status'] = 'pending'
            stage['status'] = 'running'
            stage['started_at'] = store.utcnow()
            stage['finished_at'] = None
            stage['error'] = None
            stage['commands'] = []
            manifest['status'] = 'running'
            store.write_run(self.config, manifest)
            context = Stage(self._run_dir(run_id), stage['name'], event)
            try:
                function = STAGE_FUNCTIONS[stage['name']]
                updates = function(self.config, manifest, tools, context) or {}
            except Cancelled:
                stage['status'] = 'cancelled'
                stage['finished_at'] = store.utcnow()
                stage['error'] = 'Cancelled by user.'
                stage['commands'] = context.commands
                self._finish(manifest, 'cancelled', 'Cancelled by user.')
                self._forget(run_id)
                return
            except StageError as error:
                LOGGER.error('run %s stage %s failed: %s', run_id, stage['name'], error)
                stage['status'] = 'failed'
                stage['finished_at'] = store.utcnow()
                stage['error'] = str(error)
                stage['commands'] = context.commands
                self._finish(manifest, 'failed', str(error))
                self._forget(run_id)
                return
            except Exception as error:  # programming error or unexpected tool output
                LOGGER.exception('run %s stage %s crashed', run_id, stage['name'])
                message = f'{stage["name"]}: {type(error).__name__}: {error}'
                stage['status'] = 'failed'
                stage['finished_at'] = store.utcnow()
                stage['error'] = message
                stage['commands'] = context.commands
                self._finish(manifest, 'failed', message)
                self._forget(run_id)
                return
            stage['status'] = 'completed'
            stage['finished_at'] = store.utcnow()
            stage['error'] = None
            stage['commands'] = context.commands
            manifest.update(updates)
            store.write_run(self.config, manifest)

        if event.is_set() or manifest.get('cancel_requested'):
            self._finish(manifest, 'cancelled', 'Cancelled by user.')
            self._forget(run_id)
            return
        self._finish(manifest, 'completed', None)
        self._forget(run_id)

    def _finish(self, manifest: dict[str, Any], status: str, error: str | None) -> None:
        manifest['status'] = status
        manifest['finished_at'] = store.utcnow()
        manifest['error'] = error
        store.write_run(self.config, manifest)

    def _run_dir(self, run_id: str) -> Path:
        return store.run_dir(self.config, run_id)

    def _resolve_gpu(self, manifest: dict[str, Any]) -> int:
        requested = manifest['settings'].get('gpu_id')
        devices = gpu_devices()
        if requested == -1:
            return -1
        indices = {int(device['index']) for device in devices}
        if requested is None:
            if not devices:
                return -1
            best = max(devices, key=lambda device: (device['free_mib'], -device['utilization_gpu']))
            return int(best['index'])
        if int(requested) not in indices:
            raise StageError(
                f'GPU {requested} was requested but is not present (available: '
                f'{", ".join(str(index) for index in sorted(indices)) or "none"}). Choose another GPU or CPU only.'
            )
        return int(requested)
