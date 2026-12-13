"""Project-local delivery verification for *cooperative* Antigravity workers.

This is an audit aid, not an OS sandbox. Python standard library only.
"""
from __future__ import annotations

import hashlib
import json
import ntpath
import re
from pathlib import Path, PureWindowsPath
from typing import Any

IGNORED_DIRS = {'.git', '.venv', 'venv', 'node_modules', '__pycache__', '.pytest_cache'}


def _hash_file(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open('rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            sha.update(block)
    return sha.hexdigest()


def _windows_reserved(component: str) -> bool:
    # `ntpath.isreserved` exists in Python 3.13+, with fallback for 3.10–3.12.
    if hasattr(ntpath, 'isreserved'):
        return ntpath.isreserved(component)
    if any(c in component for c in '<>:"/\\|?*') or any(ord(c) < 32 for c in component):
        return True
    stem = component.rstrip(' .').split('.')[0].upper()
    return (stem in {'CON', 'PRN', 'AUX', 'NUL'} or
            bool(re.fullmatch(r'(COM|LPT)[1-9\u00b9\u00b2\u00b3]', stem)))


def valid_relative_path(root: Path, name: str) -> bool:
    if not isinstance(name, str) or not name or '\\' in name or name.startswith('/'):
        return False
    if ':' in name or PureWindowsPath(name).is_absolute():
        return False
    parts = name.split('/')
    if any(p in ('', '.', '..') or p.endswith((' ', '.')) for p in parts):
        return False
    if any(_windows_reserved(p) for p in parts):
        return False
    target = root.joinpath(*parts)
    try:
        if not target.resolve(strict=False).is_relative_to(root.resolve()):
            return False
        current = root
        for part in parts:
            current = current / part
            if current.is_symlink():
                return False
    except (OSError, ValueError):
        return False
    return True


def protected_path(name: str) -> bool:
    """Policies and manager-owned tests cannot be part of a worker delivery."""
    parts = name.replace('\\', '/').casefold().split('/')
    leaf = parts[-1]
    if parts[0] in ('.manager-mode', '.agents', '.git') or leaf in ('agents.md', 'agents.override.md'):
        return True
    if any(p in ('tests', '__tests__', 'test') for p in parts[:-1]):
        return True
    return (leaf.startswith('test_') or leaf.endswith(('_test.py', '.test.js', '.test.ts',
                                                       '.test.jsx', '.test.tsx', '.spec.js', '.spec.ts',
                                                       '.spec.jsx', '.spec.tsx')))


def snapshot(root: Path) -> dict[str, str]:
    """Hash all regular project files except generated runner logs and common caches.

    Exclusions are not a security barrier: OS permissions must constrain worker writes.
    """
    root = root.resolve()
    output: dict[str, str] = {}
    for path in sorted(root.rglob('*')):
        parts = path.relative_to(root).parts
        if any(part in IGNORED_DIRS for part in parts):
            continue
        if len(parts) >= 2 and parts[0] == '.manager-mode' and parts[1] == 'runs':
            continue
        if path.is_symlink():
            output[path.relative_to(root).as_posix()] = '<SYMLINK>'
            continue
        if path.is_file():
            output[path.relative_to(root).as_posix()] = _hash_file(path)
    return output


def strict_json(raw: str) -> Any:
    def no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate JSON key')
            result[key] = value
        return result
    def invalid_constant(value: str) -> None:
        raise ValueError('Non-finite JSON value: ' + value)
    return json.loads(raw, object_pairs_hook=no_duplicates, parse_constant=invalid_constant)


def evaluate_delivery(*, root: Path, before: dict[str, str], after: dict[str, str],
                      expected: list[str], allowed: list[str], exit_code: int,
                      stdout: str, stderr: str, evidence: dict[str, Any]) -> dict[str, Any]:
    """Return fail-closed ACCEPT/REJECT with stable reason code."""
    root = root.resolve()
    def reject(reason: str, details: Any = None) -> dict[str, Any]:
        return {'decision': 'REJECT', 'reason': reason, 'details': details}
    if not expected or not allowed or any(not valid_relative_path(root, p) for p in expected + allowed):
        return reject('UNSAFE_PATH')
    if any(protected_path(p) for p in expected + allowed):
        return reject('PROTECTED_CHANGE', 'Worker delivery cannot alter policy or test files')
    exp_fold = [p.casefold() for p in expected]
    all_fold = [p.casefold() for p in allowed]
    if len(set(exp_fold)) != len(exp_fold) or len(set(all_fold)) != len(all_fold):
        return reject('DUPLICATE_PATH')
    if not set(exp_fold).issubset(set(all_fold)):
        return reject('INVALID_ALLOWLIST')

    if evidence.get('denied') or any(t in stderr.lower() for t in ('soft-denying', 'user denied permission', 'tool denied')):
        return reject('TOOL_DENIED')
    if exit_code != 0:
        return reject('NONZERO_EXIT', exit_code)
    try:
        cli = strict_json(stdout)
    except (ValueError, TypeError) as exc:
        return reject('INVALID_CLI_JSON', str(exc))
    if not isinstance(cli, dict) or cli.get('status') != 'SUCCESS':
        return reject('CLI_NOT_SUCCESS')
    try:
        response = cli.get('response')
        worker = strict_json(response) if isinstance(response, str) else None
    except (ValueError, TypeError) as exc:
        return reject('INVALID_WORKER_JSON', str(exc))
    if not isinstance(worker, dict):
        return reject('INVALID_WORKER_JSON')
    if worker.get('status') != 'SUCCESS':
        return reject('WORKER_NOT_SUCCESS')
    claimed = worker.get('files')
    if not isinstance(claimed, list) or not all(isinstance(p, str) for p in claimed):
        return reject('ARTIFACT_MISMATCH')
    if sorted(p.casefold() for p in claimed) != sorted(exp_fold):
        return reject('ARTIFACT_MISMATCH', claimed)
    if not evidence.get('approved_edit') or not evidence.get('log_correlated'):
        return reject('EDIT_NOT_VERIFIED')

    all_names = set(before) | set(after)
    changed = sorted(name for name in all_names if before.get(name) != after.get(name))
    allowed_folds = set(all_fold)
    violations = [p for p in changed if p.casefold() not in allowed_folds]
    if violations:
        return reject('SCOPE_VIOLATION', violations)
    for p in expected:
        if p not in after or after[p] == '<SYMLINK>' or not (root / p).is_file():
            return reject('MISSING_ARTIFACT', p)
        if before.get(p) == after[p]:
            return reject('UNCHANGED_ARTIFACT', p)
        if _hash_file(root / p) != after[p]:
            return reject('HASH_MISMATCH', p)
    return {'decision': 'ACCEPT', 'reason': 'DELIVERY_VERIFIED', 'changed_files': changed,
            'expected_files': expected}
