"""Resolve the local simulation tools and report what is ready.

A path a researcher declares in ``config/tools.json`` is honoured or reported
missing.  The dashboard never quietly runs a different executable in its place.
Auto-detection is only used when nothing was declared.
"""
from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .config import AppConfig

PYTHON_PACKAGES = ('MDAnalysis', 'mdtraj', 'numpy', 'scipy', 'vermouth', 'insane')
FORCEFIELD_FILES = (
    'martini_v3.0.0.itp',
    'martini_v3.0.0_ffbonded_v2.itp',
    'martini_v3.0.0_solvents_v1.itp',
    'martini_v3.0.0_ions_v1.itp',
    'martini_v3.0.0_phospholipids_PC_v2.itp',
)
COMMON_GROMACS = (
    '/usr/local/gromacs/2026.3/bin/gmx',
    '/usr/local/gromacs/latest/bin/gmx',
    '/usr/local/gromacs/bin/gmx',
)


@dataclass(frozen=True)
class Tool:
    name: str
    path: str | None
    version: str | None
    available: bool
    detail: str
    declared: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            'name': self.name,
            'path': self.path,
            'version': self.version,
            'available': self.available,
            'detail': self.detail,
            'declared': self.declared,
        }


@dataclass(frozen=True)
class ToolSet:
    gromacs: Tool
    martinize2: Tool
    insane: Tool
    forcefield: Path
    forcefield_missing: tuple[str, ...]

    @property
    def ready(self) -> bool:
        return (
            self.gromacs.available
            and self.martinize2.available
            and self.insane.available
            and not self.forcefield_missing
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            'ready': self.ready,
            'tools': {
                'gromacs': self.gromacs.as_dict(),
                'martinize2': self.martinize2.as_dict(),
                'insane': self.insane.as_dict(),
            },
            'forcefield': {
                'path': str(self.forcefield),
                'missing': list(self.forcefield_missing),
            },
        }


def _load_declarations(config: AppConfig) -> tuple[dict[str, str], str | None]:
    path = config.tool_config_path
    if not path.exists():
        return {}, None
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        return {}, f'{path} could not be read: {error}'
    if not isinstance(data, dict):
        return {}, f'{path} must contain a JSON object'
    return {key: value for key, value in data.items() if not key.startswith('_') and isinstance(value, str)}, None


def _resolve_executable(value: str, root: Path) -> Path | None:
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    candidate = candidate.resolve()
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return candidate
    return None


def _command_version(command: str, args: list[str], pattern: str) -> str | None:
    try:
        result = subprocess.run([command, *args], capture_output=True, text=True, timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(pattern, result.stdout + '\n' + result.stderr)
    return match.group(1) if match else None


def _metadata_version(distribution: str) -> str | None:
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return None


def _resolve_tool(name: str, declared: dict[str, str], root: Path, *, auto: Path | None, version: str | None) -> Tool:
    if name in declared:
        resolved = _resolve_executable(declared[name], root)
        if resolved is None:
            return Tool(name, None, None, False, f'declared path {declared[name]!r} is not an executable file; no substitute is used', True)
        return Tool(name, str(resolved), version, True, 'declared in config/tools.json or environment', True)
    candidate = auto if auto is not None and auto.is_file() and os.access(auto, os.X_OK) else None
    if candidate is None:
        found = shutil.which(name)
        candidate = Path(found) if found else None
    if candidate is None:
        return Tool(name, None, None, False, 'not found in the dashboard environment or PATH', False)
    return Tool(name, str(candidate.resolve()), version, True, 'detected automatically', False)


def resolve_tools(config: AppConfig) -> ToolSet:
    """Resolve executables, force-field files and versions.  No downloads."""
    declared, declaration_error = _load_declarations(config)
    env_gromacs = os.environ.get('PROT_CPLX_GROMACS')
    if env_gromacs and 'gromacs' not in declared:
        declared['gromacs'] = env_gromacs

    gromacs_auto: Path | None = None
    if 'gromacs' not in declared:
        found = shutil.which('gmx')
        if found:
            gromacs_auto = Path(found)
        else:
            for value in COMMON_GROMACS:
                if Path(value).is_file():
                    gromacs_auto = Path(value)
                    break
    gromacs = _resolve_tool(
        'gromacs', declared, config.root, auto=gromacs_auto, version=None,
    )
    if not gromacs.available and declaration_error and 'gromacs' not in declared:
        gromacs = replace(gromacs, detail=declaration_error)
    if gromacs.available:
        gromacs_version = _command_version(gromacs.path, ['--version'], r'GROMACS version:\s*([^\s]+)')
        if not gromacs_version:
            gromacs_version = _command_version(gromacs.path, ['--version'], r'GROMACS - gmx,\s*([^\s(]+)')
        gromacs = replace(gromacs, version=gromacs_version)

    # Keep the virtualenv's bin directory: resolving the python symlink would
    # point at the base interpreter and hide the venv's console scripts.
    script_dir = Path(sys.executable).parent
    martinize = _resolve_tool(
        'martinize2', declared, config.root, auto=script_dir / 'martinize2',
        version=_command_version(str(script_dir / 'martinize2'), ['--version'], r'vermouth\s+([^\s]+)') if (script_dir / 'martinize2').exists() else None,
    )
    insane = _resolve_tool(
        'insane', declared, config.root, auto=script_dir / 'insane', version=_metadata_version('insane'),
    )
    missing = [name for name in FORCEFIELD_FILES if not (config.forcefield / name).is_file()]
    return ToolSet(gromacs=gromacs, martinize2=martinize, insane=insane, forcefield=config.forcefield, forcefield_missing=tuple(missing))


def python_packages() -> list[dict[str, Any]]:
    rows = []
    for name in PYTHON_PACKAGES:
        available = importlib.util.find_spec(name) is not None
        version = None
        if available:
            for distribution in (name, name.lower()):
                version = _metadata_version(distribution)
                if version:
                    break
        rows.append({'name': name, 'available': available, 'version': version})
    return rows


def gpu_devices() -> list[dict[str, Any]]:
    """Present NVIDIA GPUs with their current use.  Empty when nvidia-smi is absent."""
    executable = shutil.which('nvidia-smi')
    if not executable:
        return []
    try:
        result = subprocess.run(
            [executable, '--query-gpu=index,name,memory.total,memory.used,utilization.gpu', '--format=csv,noheader,nounits'],
            capture_output=True, text=True, timeout=8, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    devices = []
    for line in result.stdout.splitlines():
        parts = [part.strip() for part in line.split(',')]
        if len(parts) != 5:
            continue
        try:
            index = int(parts[0])
            total = int(parts[2])
            used = int(parts[3])
            utilization = int(parts[4])
        except ValueError:
            continue
        devices.append({
            'index': index, 'name': parts[1],
            'memory_total_mib': total, 'memory_used_mib': used,
            'free_mib': max(total - used, 0), 'utilization_gpu': utilization,
        })
    return devices


def readiness(config: AppConfig) -> dict[str, Any]:
    tools = resolve_tools(config)
    packages = python_packages()
    packages_ok = all(row['available'] for row in packages)
    report = tools.as_dict()
    report.update({
        'python_packages': packages,
        'python_packages_ok': packages_ok,
        'gpus': gpu_devices(),
        'ready': bool(tools.ready and packages_ok),
        'workspace': str(config.workspace),
    })
    if not packages_ok:
        missing = [row['name'] for row in packages if not row['available']]
        report['issue'] = 'Missing Python packages: ' + ', '.join(missing)
    elif not tools.ready:
        missing = [name for name, tool in report['tools'].items() if not tool['available']]
        if report['forcefield']['missing']:
            missing.append('Martini 3 force-field files')
        report['issue'] = 'Missing or unusable: ' + ', '.join(missing)
    else:
        report['issue'] = None
    return report
