"""Project-local Git isolation for AI Manager Harness.

Self-contained script: installer copies it into the repository's local Git hooks.
Only local repo metadata is changed: info/exclude and unoccupied hook paths.
Nothing is added to Git commits. Existing user hooks are NEVER overwritten.
"""
from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
from typing import Any

MARKER = 'AI-MANAGER-HARNESS-GIT-GUARD-v1'
BEGIN = '# BEGIN ' + MARKER
END = '# END ' + MARKER
HOOK_PY = 'ai-manager-git-guard.py'
HOOK_NAMES = ('pre-commit', 'pre-push')
AGENT_MARKER = b'<!-- BEGIN PORTABLE-AI-MANAGER-HARNESS v1 -->'
BRIDGE_AGENT_MARKER = b'<!-- BEGIN PORTABLE-AI-MANAGER-BRIDGE v1 -->'
BRIDGE_MARKER = 'AI-MANAGER-HARNESS-BRIDGE-GIT-GUARD-v1'
SHELL = '''#!/bin/sh
# AI-MANAGER-HARNESS-GIT-GUARD-v1
HOOK_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
if command -v py >/dev/null 2>&1; then
  exec py -3 "$HOOK_DIR/ai-manager-git-guard.py" MODE
elif command -v python3 >/dev/null 2>&1; then
  exec python3 "$HOOK_DIR/ai-manager-git-guard.py" MODE
elif command -v python >/dev/null 2>&1; then
  exec python "$HOOK_DIR/ai-manager-git-guard.py" MODE
fi
echo "AI Manager Git Guard: Python unavailable; BLOCKED" >&2
exit 1
'''


class GitGuardError(RuntimeError):
    pass


def _portable_stderr(message: str) -> None:
    """Avoid UnicodeEncodeError in Git hooks using a legacy Windows code page."""
    encoding = sys.stderr.encoding or 'utf-8'
    print(message.encode(encoding, 'backslashreplace').decode(encoding), file=sys.stderr)


def _git(cwd: Path, *args: str, input_data: bytes | None = None, ok: bool = True) -> bytes:
    p = subprocess.run(['git', *args], cwd=cwd, input=input_data, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, check=False)
    if ok and p.returncode:
        raise GitGuardError(f"Git command failed: {' '.join(args)}: {p.stderr.decode('utf-8', 'replace').strip()}")
    return p.stdout


def repo_info(project: Path) -> dict[str, Any] | None:
    project = project.resolve()
    if not shutil.which('git'):
        return None
    test = subprocess.run(['git', 'rev-parse', '--is-inside-work-tree'], cwd=project,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False)
    if test.returncode != 0 or test.stdout.strip() != b'true':
        return None
    toplevel = Path(os.fsdecode(_git(project, 'rev-parse', '--show-toplevel')).strip()).resolve()
    try:
        rel = project.relative_to(toplevel)
    except ValueError as exc:
        raise GitGuardError('Project root is outside git toplevel') from exc
    gitdir = Path(os.fsdecode(_git(project, 'rev-parse', '--absolute-git-dir')).strip()).resolve()
    # Reject core.hooksPath: never replace user-selected hooks (repo/global/system).
    hooks_setting = subprocess.run(['git', 'config', '--show-origin', '--get', 'core.hooksPath'],
                                   cwd=project, capture_output=True, check=False)
    if hooks_setting.returncode == 0 and hooks_setting.stdout.strip():
        raise GitGuardError('Existing core.hooksPath configuration detected; refusing to overwrite Git hook policy. Integrate guard manually or use a repository without custom hooks.')
    hookdir = Path(os.fsdecode(_git(project, 'rev-parse', '--git-path', 'hooks')).strip())
    if not hookdir.is_absolute():
        hookdir = (project / hookdir).resolve()
    exclude = Path(os.fsdecode(_git(project, 'rev-parse', '--git-path', 'info/exclude')).strip())
    if not exclude.is_absolute():
        exclude = (project / exclude).resolve()
    return {'project': project, 'root': toplevel, 'prefix': rel.as_posix() if rel != Path('.') else '',
            'gitdir': gitdir, 'hooks': hookdir, 'exclude': exclude}


def _block(prefix: str) -> bytes:
    prefix = prefix.strip('/')
    head = f'/{prefix}/' if prefix else '/'
    return ('\n' + BEGIN + ' ' + (prefix or '.') + '\n'
            + head + '.manager-mode/\n'
            + head + '.agents/skills/ai-manager/\n'
            + head + 'AGENTS.md\n'
            + '*.ai-manager-upgrade-backup-*/\n'
            + '*.ai-manager-backup-*/\n'
            + END + ' ' + (prefix or '.') + '\n').encode('utf-8')



def _bridge_block(child_prefix: str) -> bytes:
    child_prefix = child_prefix.strip('/')
    if not child_prefix:
        raise GitGuardError('Bridge prefix must not be empty')
    return ('\n# BEGIN ' + BRIDGE_MARKER + ' ' + child_prefix + '\n'
            + '/' + child_prefix + '/.manager-bridge/\n'
            + '/' + child_prefix + '/AGENTS.md\n'
            + '# END ' + BRIDGE_MARKER + ' ' + child_prefix + '\n').encode('utf-8')


def bridge_info(parent: Path, child: Path) -> dict[str, Any] | None:
    """Ensure a child belongs to the same repository as its parent (or neither)."""
    base = repo_info(parent)
    nested = repo_info(child)
    if (base is None) != (nested is None):
        raise GitGuardError('Parent and child have different Git scopes; manual setup required')
    if base is not None and base['root'] != nested['root']:
        raise GitGuardError('Nested Git repository detected; refusing to claim parent hook coverage')
    return base


def preflight_bridge(parent: Path, child: Path) -> None:
    base = bridge_info(parent, child)
    if base is None:
        return
    preflight(parent)
    relative = child.resolve().relative_to(base['root']).as_posix()
    paths = _git(child, 'ls-files', '-z', '--', 'AGENTS.md', '.manager-bridge')
    tracked = [os.fsdecode(item) for item in paths.split(b'\0') if item]
    if tracked:
        raise GitGuardError('Bridge paths already tracked by Git; refusing to modify: ' + ', '.join(tracked))


def protect_bridge(parent: Path, child: Path) -> dict[str, Any]:
    preflight_bridge(parent, child)
    info = repo_info(parent)
    if info is None:
        return {'git': False, 'protected': None}
    if not status(parent).get('protected'):
        raise GitGuardError('Parent Git protection not active. Repair parent protection first')
    block = _bridge_block(child.resolve().relative_to(info['root']).as_posix())
    exclude = info['exclude']
    old = exclude.read_bytes() if exclude.is_file() else b''
    if block not in old:
        exclude.write_bytes(old + block)
    return status_bridge(parent, child)


def status_bridge(parent: Path, child: Path) -> dict[str, Any]:
    try:
        info = bridge_info(parent, child)
        if info is None:
            return {'git': False, 'protected': None}
        block = _bridge_block(child.resolve().relative_to(info['root']).as_posix())
        contents = info['exclude'].read_bytes() if info['exclude'].is_file() else b''
        return {'git': True, 'protected': status(parent).get('protected') is True and block in contents}
    except (GitGuardError, ValueError) as exc:
        return {'git': True, 'protected': False, 'reason': str(exc)}


def unprotect_bridge(parent: Path, child: Path) -> None:
    info = bridge_info(parent, child)
    if info is None:
        return
    block = _bridge_block(child.resolve().relative_to(info['root']).as_posix())
    exclude = info['exclude']
    if exclude.is_file():
        data = exclude.read_bytes()
        if block in data:
            exclude.write_bytes(data.replace(block, b'', 1))


def _ours(data: bytes) -> bool:
    return MARKER.encode('ascii') in data[:512]


def _hook_payload(name: str) -> bytes:
    return SHELL.replace('MODE', name).encode('utf-8')


def _tracked_harness(project: Path) -> list[str]:
    data = _git(project, 'ls-files', '-z', '--', 'AGENTS.md', '.manager-mode', '.agents/skills/ai-manager')
    return [os.fsdecode(x) for x in data.split(b'\0') if x]


def preflight(project: Path) -> dict[str, Any] | None:
    info = repo_info(project)
    if info is None:
        return None
    tracked = _tracked_harness(project)
    if tracked:
        raise GitGuardError('Harness paths already tracked by Git; ignoring does not untrack them. Resolve the index intentionally before installing protection: ' + ', '.join(tracked[:8]))
    hooks = info['hooks']
    if hooks.is_symlink() or info['exclude'].is_symlink():
        raise GitGuardError('Symlinked Git hooks/exclude path; refusing to modify external targets')
    for name in (*HOOK_NAMES, HOOK_PY):
        p = hooks / name
        if p.exists() or p.is_symlink():
            if not p.is_file() or not _ours(p.read_bytes()):
                raise GitGuardError(f'Git hook collision at {p}; preserving pre-existing hooks. Git isolation cannot be guaranteed until safely integrated.')
    return info


def status(project: Path) -> dict[str, Any]:
    try:
        info = repo_info(project)
        if info is None:
            return {'git': False, 'protected': None, 'reason': 'not a Git repository (re-check after git init)'}
        block = _block(info['prefix'])
        contents = info['exclude'].read_bytes() if info['exclude'].exists() else b''
        hooks = info['hooks']
        expected = {HOOK_PY: Path(__file__).resolve().read_bytes(), **{n: _hook_payload(n) for n in HOOK_NAMES}}
        protected = block in contents and all((hooks / n).is_file() and (hooks / n).read_bytes() == value for n, value in expected.items())
        return {'git': True, 'protected': protected, 'prefix': info['prefix'],
                'tracked_harness_paths': _tracked_harness(project),
                'reason': 'local Git excludes and both hooks installed' if protected else 'missing exclude block or hooks'}
    except GitGuardError as exc:
        return {'git': True, 'protected': False, 'reason': str(exc)}


def protect(project: Path) -> dict[str, Any]:
    info = preflight(project)
    if info is None:
        return {'git': False, 'protected': None, 'reason': 'not a Git repository; run git-protect after git init'}
    hooks, exclude = info['hooks'], info['exclude']
    # Copy guard to hooks, portable across project rename: never reference original project paths.
    source = Path(__file__).resolve()
    block = _block(info['prefix'])
    original = exclude.read_bytes() if exclude.exists() else b''
    touched: list[tuple[Path, bytes | None]] = []
    try:
        exclude.parent.mkdir(parents=True, exist_ok=True)
        if block not in original:
            touched.append((exclude, original if exclude.exists() else None))
            exclude.write_bytes(original + block)
        hooks.mkdir(parents=True, exist_ok=True)
        for name in (*HOOK_NAMES, HOOK_PY):
            p = hooks / name
            if p.is_file() and p.read_bytes() == (source.read_bytes() if name == HOOK_PY else _hook_payload(name)):
                continue
            touched.append((p, p.read_bytes() if p.exists() else None))
            p.write_bytes(source.read_bytes() if name == HOOK_PY else _hook_payload(name))
            if os.name != 'nt':
                p.chmod(p.stat().st_mode | 0o111)
    except Exception:
        for path, prior in reversed(touched):
            if prior is None and path.exists(): path.unlink()
            elif prior is not None: path.write_bytes(prior)
        raise
    return status(project)


def unprotect(project: Path) -> dict[str, Any]:
    info = repo_info(project)
    if info is None:
        return {'git': False, 'removed': False}
    exclude = info['exclude']
    original = exclude.read_bytes() if exclude.exists() else b''
    block = _block(info['prefix'])
    if block in original:
        exclude.write_bytes(original.replace(block, b'', 1))
    # Hooks are per Git repo; retain when OTHER installed project blocks remain.
    remainder = exclude.read_bytes() if exclude.exists() else b''
    if BEGIN.encode('ascii') not in remainder and BRIDGE_MARKER.encode('ascii') not in remainder:
        hooks = info['hooks']
        expected = {HOOK_PY: Path(__file__).resolve().read_bytes(), **{n: _hook_payload(n) for n in HOOK_NAMES}}
        for name, payload in expected.items():
            p = hooks / name
            if p.is_file() and p.read_bytes() == payload:
                p.unlink()
    return {'git': True, 'removed': True}


def _unsafe_path(path: str) -> bool:
    normalized = path.replace('\\', '/')
    parts = PurePosixPath(normalized).parts
    if '.manager-mode' in parts or '.manager-bridge' in parts:
        return True
    if any('.ai-manager-upgrade-backup-' in part or '.ai-manager-backup-' in part for part in parts):
        return True
    if any(parts[i:i+3] == ('.agents', 'skills', 'ai-manager') for i in range(len(parts) - 2)):
        return True
    return False


def _contains_agent_marker(root: Path, spec: str) -> bool:
    p = subprocess.run(['git', 'show', spec], cwd=root, capture_output=True, check=False)
    if p.returncode:
        raise GitGuardError(f'Could not inspect staged/committed AGENTS.md: {spec}')
    return AGENT_MARKER in p.stdout or BRIDGE_AGENT_MARKER in p.stdout


def check_precommit(root: Path) -> int:
    names = _git(root, 'diff', '--cached', '--name-only', '--diff-filter=ACMR', '-z').split(b'\0')
    blocked = []
    for raw in names:
        if not raw: continue
        path = os.fsdecode(raw)
        if _unsafe_path(path):
            blocked.append(path)
        elif PurePosixPath(path).name == 'AGENTS.md' and _contains_agent_marker(root, ':' + path):
            blocked.append(path)
    if blocked:
        _portable_stderr('AI Manager Git Guard BLOCKED commit: harness content staged: ' + ', '.join(blocked))
        return 1
    return 0


def check_prepush(root: Path, refs: bytes) -> int:
    seen: set[str] = set()
    for line in refs.splitlines():
        fields = line.split()
        if len(fields) != 4:
            raise GitGuardError('Invalid pre-push ref input; refusing to push')
        _local_ref, local_sha, _remote_ref, remote_sha = [os.fsdecode(x) for x in fields]
        if set(local_sha) == {'0'}:  # deletion push
            continue
        if not all(c in '0123456789abcdefABCDEF' for c in local_sha):
            raise GitGuardError('Invalid ref SHA; refusing push')
        rev_range = [local_sha]
        if set(remote_sha) != {'0'}:
            if not all(c in '0123456789abcdefABCDEF' for c in remote_sha):
                raise GitGuardError('Invalid remote SHA; refusing push')
            rev_range.append('^' + remote_sha)
        commits = _git(root, 'rev-list', *rev_range).splitlines()
        for rawsha in commits:
            sha = rawsha.decode('ascii')
            if sha in seen: continue
            seen.add(sha)
            files = _git(root, 'diff-tree', '--no-commit-id', '--name-only', '-r', '--root', '-z', sha).split(b'\0')
            for item in files:
                if not item: continue
                path = os.fsdecode(item)
                if _unsafe_path(path) or (PurePosixPath(path).name == 'AGENTS.md' and _contains_agent_marker(root, f'{sha}:{path}')):
                    _portable_stderr(f'AI Manager Git Guard BLOCKED push: commit {sha[:12]} includes harness file {path}')
                    return 1
    return 0


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in ('pre-commit', 'pre-push'):
        _portable_stderr('Invalid git guard invocation')
        return 2
    root = Path(os.fsdecode(_git(Path.cwd(), 'rev-parse', '--show-toplevel')).strip())
    try:
        return check_precommit(root) if sys.argv[1] == 'pre-commit' else check_prepush(root, sys.stdin.buffer.read())
    except (GitGuardError, OSError, ValueError) as exc:
        _portable_stderr(f'AI Manager Git Guard BLOCKED: {exc}')
        return 1


if __name__ == '__main__':
    sys.exit(main())
