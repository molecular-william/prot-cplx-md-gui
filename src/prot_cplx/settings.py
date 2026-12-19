"""Validation of user-facing run settings.

Only the coarse-grained Martini 3 / POPC path is exposed in this first
scaffold.  Extra fields in a payload are refused rather than silently ignored,
so a UI bug cannot create a run that quietly uses a different protocol.
"""
from __future__ import annotations

import math
import secrets
from typing import Any

SUPPORTED_LIPIDS = ('POPC',)
ORIENTATIONS = ('auto', 'keep')
MAX_NAME = 120


def parse_name(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError('name must be text')
    name = value.strip()
    if not name:
        raise ValueError('name is required')
    if len(name) > MAX_NAME:
        raise ValueError(f'name must be at most {MAX_NAME} characters')
    if any(ord(character) < 32 for character in name):
        raise ValueError('name must not contain control characters')
    return name


def _float(value: Any, name: str, *, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f'{name} must be a number')
    number = float(value)
    if not math.isfinite(number) or number < low or number > high:
        raise ValueError(f'{name} must be between {low:g} and {high:g}')
    return number


def _gpu(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError('gpu_id must be an integer, -1 for CPU, or null for automatic selection')
    if value < -1 or value > 15:
        raise ValueError('gpu_id must be -1 (CPU), null (auto), or a GPU index from 0 to 15')
    return value


def validate_membrane_chains(value: Any, chain_ids: list[str]) -> list[str]:
    if not isinstance(value, list) or not value:
        raise ValueError('choose at least one chain to embed in the membrane')
    if any(not isinstance(item, str) for item in value):
        raise ValueError('membrane_chains must be a list of chain IDs')
    allowed = set(chain_ids)
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise ValueError('unknown chain(s) in membrane_chains: ' + ', '.join(unknown))
    if len(set(value)) != len(value):
        raise ValueError('membrane_chains contains a duplicate chain')
    # Keep the structure order so group/index files are deterministic.
    return [chain for chain in chain_ids if chain in set(value)]


def parse_run_settings(payload: dict[str, Any], defaults: dict[str, Any], chain_ids: list[str]) -> dict[str, Any]:
    """Return a complete, concrete settings dictionary or raise ValueError."""
    if not isinstance(payload, dict):
        raise ValueError('settings must be an object')
    merged: dict[str, Any] = {}
    for key, value in defaults.items():
        merged[key] = value
    for key, value in payload.items():
        if key in {'membrane_chains'}:
            continue
        if key not in defaults:
            raise ValueError(f'unknown setting: {key}')
        if value is None and key in {'box_xy_nm', 'box_z_nm', 'gpu_id'}:
            merged[key] = value
        elif value is not None:
            merged[key] = value
    settings: dict[str, Any] = {
        'membrane_chains': validate_membrane_chains(payload.get('membrane_chains', defaults.get('membrane_chains')), chain_ids),
        'lipid': merged.get('lipid'),
        'orientation': merged.get('orientation'),
        'salt_molar': _float(merged.get('salt_molar'), 'salt_molar', low=0.0, high=1.0),
        'temperature_K': _float(merged.get('temperature_K'), 'temperature_K', low=250.0, high=400.0),
        'box_xy_nm': _float(merged.get('box_xy_nm'), 'box_xy_nm', low=6.0, high=60.0),
        'box_z_nm': _float(merged.get('box_z_nm'), 'box_z_nm', low=7.0, high=80.0),
        'equilibration_ns': _float(merged.get('equilibration_ns'), 'equilibration_ns', low=0.01, high=50.0),
        'production_ns': _float(merged.get('production_ns'), 'production_ns', low=0.01, high=1000.0),
        'gpu_id': _gpu(merged.get('gpu_id')),
    }
    if settings['lipid'] not in SUPPORTED_LIPIDS:
        raise ValueError('only POPC is supported in this scaffold')
    if settings['orientation'] not in ORIENTATIONS:
        raise ValueError('orientation must be "auto" or "keep"')
    if settings['box_z_nm'] <= settings['box_xy_nm']:
        raise ValueError('box_z_nm must be larger than box_xy_nm for a membrane system')
    return settings


def new_seed() -> int:
    return secrets.randbelow(2**31 - 1) + 1
