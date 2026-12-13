"""Install/remove a lightweight child-IDE bridge to one parent Harness.

A child Bridge has no worker configuration, execution state or separate Gate.
"""
from __future__ import annotations

import json
import os
from pathlib import Path, PureWindowsPath
import shutil

import git_guard

SOURCE = Path(__file__).resolve().parents[2]
BEGIN = '<!-- BEGIN PORTABLE-AI-MANAGER-BRIDGE v1 -->'
END = '<!-- END PORTABLE-AI-MANAGER-BRIDGE v1 -->'
INSTALL_MARKER = 'ai-manager-harness-v1.0'
BRIDGE_MARKER = 'ai-manager-bridge-v1.0'


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8')
    except UnicodeDecodeError as exc:
        raise RuntimeError(f'{path} must be UTF-8; file left unchanged') from exc


def child_path(parent: Path, relative: str) -> tuple[Path, str]:
    parent = parent.resolve()
    if not isinstance(relative, str) or not relative or '\\' in relative or relative.startswith('/') or PureWindowsPath(relative).is_absolute():
        raise RuntimeError('Child must be a forward-slash relative path under parent')
    parts = relative.split('/')
    if any(x in ('', '.', '..') or x.endswith((' ', '.')) or ':' in x for x in parts):
        raise RuntimeError('Unsafe child path')
    child = parent.joinpath(*parts)
    if any(p.is_symlink() for p in (child, *[parent.joinpath(*parts[:i]) for i in range(1, len(parts))])):
        raise RuntimeError('Symlinks not allowed in bridge child path')
    if not child.is_dir() or not child.resolve().is_relative_to(parent):
        raise RuntimeError('Child build folder must exist inside parent project')
    return child.resolve(), child.resolve().relative_to(parent).as_posix()


def _registry_path(parent: Path) -> Path:
    return parent / '.manager-mode/bridges.json'


def _registered(parent: Path) -> list[str]:
    path = _registry_path(parent)
    if path.is_symlink():
        raise RuntimeError('Symlinked bridge registry not allowed')
    if not path.is_file():
        return []
    content = json.loads(_read(path))
    if not isinstance(content, dict) or not isinstance(content.get('children'), list):
        raise RuntimeError('Invalid bridge registry')
    values = content['children']
    if not all(isinstance(x, str) for x in values) or len(values) != len(set(values)):
        raise RuntimeError('Invalid bridge registry entries')
    return values


def _save_registry(parent: Path, children: list[str]) -> None:
    path = _registry_path(parent)
    if children:
        path.write_text(json.dumps({'schema': 1, 'children': sorted(children)}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    elif path.exists():
        path.unlink()


def _check_parent(parent: Path) -> None:
    marker = parent / '.manager-mode/INSTALL_MARKER'
    if not marker.is_file() or _read(marker).strip() != INSTALL_MARKER:
        raise RuntimeError('Parent Harness not installed')
    if not (parent / '.manager-mode/scripts/harness.py').is_file():
        raise RuntimeError('Parent runtime missing')


def _managed_block(relative: str) -> str:
    template = _read(SOURCE / '.manager-mode/BRIDGE_AGENTS_TEMPLATE.md').strip()
    body = 'This child path relative to the shared parent is `' + relative + '`.\n\n' + template
    return BEGIN + '\n' + body + '\n' + END + '\n'


def _remove_block(value: str) -> str:
    if value.count(BEGIN) != 1 or value.count(END) != 1 or value.index(BEGIN) >= value.index(END):
        raise RuntimeError('Bridge AGENTS.md markers missing/modified; refusing to remove')
    prefix, rest = value.split(BEGIN, 1)
    _, suffix = rest.split(END, 1)
    result = (prefix.rstrip('\r\n') + suffix).strip('\r\n')
    return result + '\n' if result else ''


def install_bridge(parent: Path, relative: str) -> None:
    parent = parent.resolve()
    _check_parent(parent)
    child, rel = child_path(parent, relative)
    prior = _registered(parent)
    if rel in prior:
        raise RuntimeError(f'Bridge already installed: {rel}')
    bridge_dir = child / '.manager-bridge'
    if (child / '.manager-mode').exists():
        raise RuntimeError('Child already has a separate Harness; resolve it before installing a Bridge')
    agents = child / 'AGENTS.md'
    if bridge_dir.exists() or bridge_dir.is_symlink():
        raise RuntimeError(f'Existing .manager-bridge not owned by this installer: {bridge_dir}')
    if agents.is_symlink() or (agents.exists() and not agents.is_file()):
        raise RuntimeError('Child AGENTS.md must be a regular non-symlink file')
    existing = _read(agents) if agents.is_file() else ''
    if BEGIN in existing or END in existing:
        raise RuntimeError('Child AGENTS.md already contains Bridge markers')
    git_guard.preflight_bridge(parent, child)
    old_registry = _registry_path(parent).read_bytes() if _registry_path(parent).is_file() else None
    try:
        bridge_dir.mkdir()
        shutil.copy2(SOURCE / '.manager-mode/BRIDGE_TEMPLATE.py', bridge_dir / 'bridge.py')
        rel_root = Path(os.path.relpath(parent, child)).as_posix()
        (bridge_dir / 'bridge.json').write_text(json.dumps({'schema': 1, 'harness_root_rel': rel_root}, indent=2) + '\n', encoding='utf-8')
        (bridge_dir / 'INSTALL_MARKER').write_text(BRIDGE_MARKER + '\n', encoding='utf-8')
        agents.write_text(existing + ('\n' if existing and not existing.endswith('\n') else '') + '\n' + _managed_block(rel), encoding='utf-8')
        _save_registry(parent, [*prior, rel])
        protected = git_guard.protect_bridge(parent, child)
        if protected.get('protected') is False:
            raise RuntimeError('Git bridge protection not installed')
    except Exception:
        try:
            git_guard.unprotect_bridge(parent, child)
        except Exception:
            pass
        if bridge_dir.exists():
            shutil.rmtree(bridge_dir)
        if agents.is_file():
            if existing:
                agents.write_text(existing, encoding='utf-8')
            else:
                agents.unlink()
        registry = _registry_path(parent)
        if old_registry is None and registry.exists(): registry.unlink()
        elif old_registry is not None: registry.write_bytes(old_registry)
        raise
    print(f'BRIDGE INSTALLED: {child}\nShared parent: {parent}\nOpen CHILD in VS Code and start a NEW Codex conversation.')


def uninstall_bridge(parent: Path, relative: str) -> None:
    parent = parent.resolve()
    _check_parent(parent)
    child, rel = child_path(parent, relative)
    prior = _registered(parent)
    if rel not in prior:
        raise RuntimeError('Bridge not registered under this parent')
    bridge_dir = child / '.manager-bridge'
    marker = bridge_dir / 'INSTALL_MARKER'
    agents = child / 'AGENTS.md'
    if bridge_dir.is_symlink() or marker.is_symlink() or not marker.is_file() or _read(marker).strip() != BRIDGE_MARKER:
        raise RuntimeError('Bridge install marker missing or unsafe; refusing to delete')
    if agents.is_symlink() or not agents.is_file():
        raise RuntimeError('Child AGENTS.md missing or unsafe; refusing to delete')
    text = _read(agents)
    restored = _remove_block(text)
    allowed_names = {'bridge.py', 'bridge.json', 'INSTALL_MARKER', '__pycache__'}
    if any(f.name not in allowed_names for f in bridge_dir.iterdir()):
        raise RuntimeError('Unknown file in .manager-bridge; refusing to delete')
    git_guard.unprotect_bridge(parent, child)
    # The Bridge keeps no user data or state. Restore existing child instructions.
    if restored: agents.write_text(restored, encoding='utf-8')
    else: agents.unlink()
    shutil.rmtree(bridge_dir)
    _save_registry(parent, [x for x in prior if x != rel])
    print(f'BRIDGE REMOVED: {child}\nParent Harness kept intact.')


def get_bridges(parent: Path) -> list[str]:
    return _registered(parent.resolve())
