"""Install or remove the project-local harness without touching Codex global settings.

python install.py install --target "C:\\path\\to\\project"
python install.py uninstall --target "C:\\path\\to\\project"

Uninstall archives runtime/history outside the project; it never silently deletes it.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
from pathlib import Path
import json
import re
import shutil
import sys
import uuid

import git_guard
import bridge_core

SOURCE = Path(__file__).resolve().parents[2]
BEGIN = '<!-- BEGIN PORTABLE-AI-MANAGER-HARNESS v1 -->'
END = '<!-- END PORTABLE-AI-MANAGER-HARNESS v1 -->'
COPIES = ['.manager-mode', '.agents/skills/ai-manager']


def _read_utf8(path: Path) -> str:
    """Fail closed on legacy encodings: never replace undecodable user bytes."""
    try:
        return path.read_text(encoding='utf-8')
    except UnicodeDecodeError as exc:
        raise RuntimeError(
            f'{path} is not valid UTF-8. No changes were made to this file. '
            'Back it up and convert it to UTF-8 explicitly before retrying; '
            'do not overwrite or guess its original encoding.'
        ) from exc


def _portable_print(*values: object, stream=None) -> None:
    """Safe diagnostic output even with a strict CP1252 Windows console."""
    stream = sys.stdout if stream is None else stream
    message = ' '.join(str(value) for value in values)
    encoding = getattr(stream, 'encoding', None) or 'utf-8'
    try:
        message.encode(encoding)
    except UnicodeEncodeError:
        message = message.encode(encoding, errors='backslashreplace').decode(encoding)
    print(message, file=stream)


def _ignore_runtime_state(folder: str, names: list[str]) -> set[str]:
    """Never replicate prior run history into a fresh installation/test fixture.

    The same installer module is also bundled inside each installed project for
    its self-tests, so SOURCE can point to a live project rather than a clean ZIP.
    """
    here = Path(folder).resolve().relative_to(SOURCE)
    omit = {name for name in names if name == '__pycache__' or name.endswith('.pyc')}
    if here == Path('.manager-mode'):
        omit.update({'runs', 'locks', 'INSTALL_MARKER', 'bridges.json'})
    elif here == Path('.manager-mode/jobs'):
        omit.update(name for name in names if name != 'EXAMPLE.json')
    elif here == Path('.manager-mode/plans'):
        omit.update(name for name in names if name != 'EXAMPLE.json')
    return omit


def install(target: Path) -> None:
    target = target.resolve()
    agents = target / 'AGENTS.md'
    if target == SOURCE or SOURCE.is_relative_to(target):
        raise RuntimeError('Do not install inside the kit source directory or its ancestor')
    for item in COPIES:
        if (target / item).exists():
            raise RuntimeError(f'Refusing to overwrite existing folder: {target / item}')
    existing = _read_utf8(agents) if agents.is_file() else ''
    if BEGIN in existing or END in existing:
        raise RuntimeError('AGENTS.md already contains harness markers')
    if agents.is_symlink() or (agents.exists() and not agents.is_file()):
        raise RuntimeError('AGENTS.md must be a regular non-symlink file')
    target.mkdir(parents=True, exist_ok=True)
    git_guard.preflight(target)  # Fail closed on tracked harness or existing custom hooks.
    copied: list[Path] = []
    try:
        for item in COPIES:
            dest = target / item
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(SOURCE / item, dest, ignore=_ignore_runtime_state if item == '.manager-mode' else None)
            copied.append(dest)
        (target / '.manager-mode' / 'INSTALL_MARKER').write_text('ai-manager-harness-v1.0\n', encoding='utf-8')
        body = _read_utf8(SOURCE / '.manager-mode' / 'AGENTS_TEMPLATE.md').strip()
        suffix = '\n\n' if existing and not existing.endswith('\n\n') else ''
        block = BEGIN + '\n' + body + '\n' + END + '\n'
        agents.write_text(existing + suffix + block, encoding='utf-8')
        git_guard.protect(target)
    except Exception:
        git_guard.unprotect(target)
        for dest in reversed(copied):
            if dest.exists(): shutil.rmtree(dest)
        if agents.exists():
            if existing: agents.write_text(existing, encoding='utf-8')
            else: agents.unlink()
        raise
    _portable_print(f'INSTALLED: {target}')
    _portable_print('Next: open this folder in VS Code and START A NEW Codex conversation.')


def uninstall(target: Path) -> None:
    target = target.resolve()
    if bridge_core.get_bridges(target):
        raise RuntimeError('Child Bridges still installed; run bridge-uninstall for each before uninstalling the parent')
    agents = target / 'AGENTS.md'
    marker = target / '.manager-mode' / 'INSTALL_MARKER'
    if not marker.is_file() or marker.read_text(encoding='utf-8').strip() != 'ai-manager-harness-v1.0':
        raise RuntimeError('Expected install marker not found; leaving all files unchanged')
    if agents.is_symlink() or not agents.is_file():
        raise RuntimeError('Cannot locate a safe AGENTS.md; leaving all files unchanged')
    current = _read_utf8(agents)
    if current.count(BEGIN) != 1 or current.count(END) != 1 or current.index(BEGIN) > current.index(END):
        raise RuntimeError('AGENTS.md markers changed; cannot safely uninstall')
    before, tail = current.split(BEGIN, 1)
    _, after = tail.split(END, 1)
    new_content = (before.rstrip('\r\n') + after).strip('\r\n')
    git_scope = git_guard.repo_info(target)
    backup_parent = git_scope['root'].parent if git_scope else target.parent
    archive = backup_parent / (target.name + '.ai-manager-backup-' +
                               datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:6])
    archive.mkdir(parents=False, exist_ok=False)
    git_guard.unprotect(target)
    try:
        for item in COPIES:
            src = target / item
            if src.is_dir():
                dst = archive / item
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(dst))
        if new_content:
            agents.write_text(new_content + '\n', encoding='utf-8')
        else:
            agents.unlink()
        # Remove only empty shared directories (never modify other skills).
        for rel in ['.agents/skills', '.agents']:
            folder = target / rel
            if folder.is_dir() and not any(folder.iterdir()): folder.rmdir()
    except Exception as exc:
        raise RuntimeError(f'Uninstall partly completed; review backup {archive}: {exc}') from exc
    _portable_print(f'UNINSTALLED: {target}')
    _portable_print(f'Archived harness, user config and run history OUTSIDE project: {archive}')
    _portable_print('Start a NEW Codex conversation after removal.')


def _portable_record(path: Path, project: Path) -> dict:
    """Rebase only runner-owned paths; keep all worker evidence and results intact."""
    try:
        record = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, ValueError) as exc:
        raise RuntimeError(f'Invalid run record: {path}: {exc}') from exc
    if not isinstance(record, dict):
        raise RuntimeError(f'Run record is not an object: {path}')
    run_rel = path.parent.relative_to(project).as_posix()
    record['run_dir'] = run_rel
    tests = record.get('tests', [])
    if isinstance(tests, list):
        for result in tests:
            if not isinstance(result, dict) or not isinstance(result.get('log'), str):
                continue
            # An old Windows absolute test log is rebased only if a matching
            # runner-owned test-NN.json file exists beside this run record.
            name = result['log'].replace('\\', '/').rsplit('/', 1)[-1]
            if re.fullmatch(r'test-\d{2}\.json', name, flags=re.IGNORECASE) and (path.parent / name).is_file():
                result['log'] = f'{run_rel}/{name}'
    return record


def upgrade(target: Path) -> None:
    """Patch installed runtime without erasing project configs, jobs, source or runs.

    Always archive every replaced file and each migrated record outside the
    project. Not an Antigravity call. Safe to use after renaming the project.
    """
    target = target.resolve()
    if target == SOURCE or SOURCE.is_relative_to(target):
        raise RuntimeError('Do not upgrade inside the kit source directory or its ancestor')
    marker = target / '.manager-mode' / 'INSTALL_MARKER'
    if not marker.is_file() or marker.read_text(encoding='utf-8').strip() != 'ai-manager-harness-v1.0':
        raise RuntimeError('Existing v1.0 install marker missing; refusing to change files')
    agents = target / 'AGENTS.md'
    if agents.is_symlink() or not agents.is_file():
        raise RuntimeError('AGENTS.md missing or unsafe; refusing upgrade')
    content = _read_utf8(agents)
    if content.count(BEGIN) != 1 or content.count(END) != 1 or content.index(BEGIN) > content.index(END):
        raise RuntimeError('Harness AGENTS.md markers missing/modified; refusing upgrade')

    # Upgrade only managed kit files; preserve project config, jobs, history and user AGENTS content.
    managed = [
        '.manager-mode/scripts/bridge_core.py',
        '.manager-mode/scripts/plan_engine.py',
        '.manager-mode/tests/test_plan_engine.py',
        '.manager-mode/plans/EXAMPLE.json',
        '.manager-mode/BRIDGE_TEMPLATE.py',
        '.manager-mode/BRIDGE_AGENTS_TEMPLATE.md',
        '.manager-mode/tests/test_child_bridge.py',
        '.manager-mode/scripts/harness.py',
        '.manager-mode/scripts/git_guard.py',
        '.manager-mode/scripts/installer_core.py',
        '.manager-mode/tests/test_portability.py',
        '.manager-mode/tests/test_harness.py',
        '.manager-mode/tests/test_git_isolation.py',
        '.manager-mode/tests/test_encoding_portability.py',
        '.manager-mode/AGENTS_TEMPLATE.md',
        '.manager-mode/PLAYBOOK.md',
        '.manager-mode/WORKER_CONTRACT.md',
        '.agents/skills/ai-manager/SKILL.md',
        '.manager-mode/README.md',
    ]
    jobs = [(SOURCE / name, target / name) for name in managed]
    git_guard.preflight(target)
    # Preserve the part of AGENTS.md outside the marked manager block.
    new_template = (SOURCE / '.manager-mode/AGENTS_TEMPLATE.md').read_text(encoding='utf-8').strip()
    prefix, tail = content.split(BEGIN, 1)
    _old_managed, suffix = tail.split(END, 1)
    updated_agents = prefix + BEGIN + '\n' + new_template + '\n' + END + suffix
    # Existing Child Bridges are active entrypoints when VS Code opens only a
    # nested build root. Update their managed instruction block too, preserving
    # user-authored text and the stable parent-relative bridge configuration.
    child_agents: dict[Path, str] = {}
    for relative in bridge_core.get_bridges(target):
        child, rel = bridge_core.child_path(target, relative)
        bridge_marker = child / '.manager-bridge/INSTALL_MARKER'
        agent_file = child / 'AGENTS.md'
        if (not bridge_marker.is_file() or bridge_marker.is_symlink() or
                bridge_marker.read_text(encoding='utf-8').strip() != bridge_core.BRIDGE_MARKER or
                agent_file.is_symlink() or not agent_file.is_file()):
            raise RuntimeError(f'Unverified Bridge at {rel}; refusing upgrade')
        original = _read_utf8(agent_file)
        if (original.count(bridge_core.BEGIN) != 1 or original.count(bridge_core.END) != 1 or
                original.index(bridge_core.BEGIN) >= original.index(bridge_core.END)):
            raise RuntimeError(f'Bridge instructions modified at {rel}; refusing upgrade')
        prefix, tail = original.split(bridge_core.BEGIN, 1)
        _previous, suffix = tail.split(bridge_core.END, 1)
        # Use the extracted kit as the authoritative new bridge template.
        bridge_body = (SOURCE / '.manager-mode/BRIDGE_AGENTS_TEMPLATE.md').read_text(encoding='utf-8').strip()
        updated = (prefix + bridge_core.BEGIN + '\n' +
                   'This child path relative to the shared parent is `' + rel + '`.\n\n' +
                   bridge_body + '\n' + bridge_core.END + suffix)
        child_agents[agent_file] = updated
    records = sorted((target / '.manager-mode' / 'runs').glob('*/record.json'))
    normalized: dict[Path, dict] = {}
    for source, destination in jobs:
        if not source.is_file():
            raise RuntimeError(f'Missing bundled upgrade file: {source}')
        if destination.is_symlink():
            raise RuntimeError(f'Refusing to replace symlink: {destination}')
    for record in records:
        if record.is_symlink() or not record.resolve().is_relative_to(target):
            raise RuntimeError(f'Unsafe run record path: {record}')
        normalized[record] = _portable_record(record, target)

    changed: list[Path] = []
    for source, destination in jobs:
        if not destination.is_file() or destination.read_bytes() != source.read_bytes():
            changed.append(destination)
    for path, new_data in normalized.items():
        if json.loads(path.read_text(encoding='utf-8')) != new_data:
            changed.append(path)
    if content != updated_agents:
        changed.append(agents)
    for child_file, updated in child_agents.items():
        if _read_utf8(child_file) != updated:
            changed.append(child_file)
    git_before = git_guard.status(target)
    if not changed and (not git_before['git'] or git_before['protected']):
        _portable_print(f'ALREADY UP TO DATE: {target}')
        return

    git_scope = git_guard.repo_info(target)
    backup_parent = git_scope['root'].parent if git_scope else target.parent
    archive = backup_parent / (target.name + '.ai-manager-upgrade-backup-' +
                               datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:6])
    archive.mkdir(parents=False, exist_ok=False)
    existed: dict[Path, bool] = {}
    # Backup first so interrupted/failed updates can be restored.
    try:
        for path in changed:
            existed[path] = path.is_file()
            if existed[path]:
                backup = archive / path.relative_to(target)
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, backup)
        (archive / 'MANIFEST.txt').write_text(
            'Original files replaced by AI Manager Harness v1.1.1 upgrade.\n'
            'Files not present in backup were newly created.\n' +
            '\n'.join(path.relative_to(target).as_posix() for path in changed) + '\n',
            encoding='utf-8')
        for source, destination in jobs:
            if destination not in changed:
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
        if agents in changed:
            agents.write_text(updated_agents, encoding='utf-8')
        for child_file, updated in child_agents.items():
            if child_file in changed:
                child_file.write_text(updated, encoding='utf-8')
        for path, data in normalized.items():
            if path not in changed:
                continue
            temporary = path.with_name(path.name + '.upgrade-' + uuid.uuid4().hex[:8])
            try:
                temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
                temporary.replace(path)
            finally:
                if temporary.exists(): temporary.unlink()
        git_guard.protect(target)
        for relative in bridge_core.get_bridges(target):
            child, rel = bridge_core.child_path(target, relative)
            result = git_guard.protect_bridge(target, child)
            if result.get('protected') is False:
                raise RuntimeError('Child Bridge Git isolation failed during upgrade: ' + rel)
    except Exception as exc:
        for path in changed:
            backup = archive / path.relative_to(target)
            if existed.get(path) and backup.is_file():
                shutil.copy2(backup, path)
            elif not existed.get(path) and path.exists():
                path.unlink()
        raise RuntimeError(f'Upgrade failed; files restored from {archive}: {exc}') from exc

    _portable_print(f'UPGRADED TO 1.1.1: {target}')
    _portable_print(f'Migrated {sum(1 for path in records if path in changed)} run record(s) to project-relative paths.')
    _portable_print(f'Backup of modified files (outside project): {archive}')
    _portable_print('Next: run doctor and status from your project folder. No worker was called.')


def git_protect(target: Path) -> None:
    target = target.resolve()
    if not (target / '.manager-mode' / 'INSTALL_MARKER').is_file():
        raise RuntimeError('Harness is not installed in this target')
    report = git_guard.protect(target)
    if report.get('protected') is False:
        raise RuntimeError('Parent Git protection not active')
    for relative in bridge_core.get_bridges(target):
        child, _rel = bridge_core.child_path(target, relative)
        bridge_report = git_guard.protect_bridge(target, child)
        if bridge_report.get('protected') is False:
            raise RuntimeError('Child Bridge Git isolation incomplete: ' + relative)
    _portable_print(json.dumps({'parent': report, 'bridges': bridge_core.get_bridges(target)}, ensure_ascii=True, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['install', 'uninstall', 'upgrade', 'git-protect', 'bridge-install', 'bridge-uninstall', 'bridge-list'])
    parser.add_argument('--target', required=True)
    parser.add_argument('--child', help='child path relative to --target, e.g. firmware')
    args = parser.parse_args()
    if args.action == 'install': install(Path(args.target))
    elif args.action == 'uninstall': uninstall(Path(args.target))
    elif args.action == 'upgrade': upgrade(Path(args.target))
    elif args.action == 'git-protect': git_protect(Path(args.target))
    elif args.action == 'bridge-list':
        _portable_print(json.dumps({'children': bridge_core.get_bridges(Path(args.target))}, ensure_ascii=True, indent=2))
    else:
        if not args.child: raise RuntimeError('--child is required for bridge-install and bridge-uninstall')
        if args.action == 'bridge-install': bridge_core.install_bridge(Path(args.target), args.child)
        else: bridge_core.uninstall_bridge(Path(args.target), args.child)


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, OSError, UnicodeError, ValueError) as exc:
        _portable_print('ERROR:', exc, stream=sys.stderr)
        sys.exit(2)
