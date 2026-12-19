"""Runtime paths for the Complex MD dashboard.

The repository root holds source, bundled force-field files and examples.  A
workspace holds mutable state only: uploaded drafts, run directories and the
analysis outputs.  Tests pass a temporary workspace so they never touch the
researcher's runs.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _default_root() -> Path:
    # src/prot_cplx/config.py -> repository root
    return Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class AppConfig:
    root: Path
    workspace: Path
    templates: Path
    static: Path
    forcefield: Path
    examples: Path
    tool_config_path: Path
    worker_enabled: bool

    @property
    def runs_dir(self) -> Path:
        return self.workspace / 'runs'

    @property
    def drafts_dir(self) -> Path:
        return self.workspace / 'drafts'


def load_config(
    root: str | Path | None = None,
    workspace: str | Path | None = None,
    *,
    worker: bool | None = None,
) -> AppConfig:
    """Build the one configuration object the app and worker share."""
    root_path = Path(root or os.environ.get('PROT_CPLX_ROOT') or _default_root()).resolve()
    workspace_path = Path(
        workspace or os.environ.get('PROT_CPLX_WORKSPACE') or (root_path / 'workspace')
    ).resolve()
    if worker is None:
        worker = os.environ.get('PROT_CPLX_WORKER', '1') != '0'
    package_dir = root_path / 'src' / 'prot_cplx'
    # An editable checkout uses the source tree; the package directory is the
    # same thing here.  Looking in the package keeps wheel installs working too.
    package_dir = Path(__file__).resolve().parent
    return AppConfig(
        root=root_path,
        workspace=workspace_path,
        templates=package_dir / 'templates',
        static=package_dir / 'static',
        forcefield=package_dir / 'forcefields' / 'martini3',
        examples=package_dir / 'examples',
        tool_config_path=root_path / 'config' / 'tools.json',
        worker_enabled=worker,
    )
