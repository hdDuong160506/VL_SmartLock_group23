"""Lightweight project-child bridge for the parent AI Manager Harness.

This is a dispatcher, not a second runtime. It never launches a worker unless
explicitly called as `run ... --execute`, and it does not bypass approvals.
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

BRIDGE = Path(__file__).resolve().parent
CHILD = BRIDGE.parent


def locate() -> tuple[Path, dict]:
    path = BRIDGE / 'bridge.json'
    try:
        cfg = json.loads(path.read_text(encoding='utf-8'))
        parent_spec = cfg['harness_root_rel']
        if not isinstance(parent_spec, str) or not parent_spec or Path(parent_spec).is_absolute():
            raise ValueError('invalid parent path')
        root = (CHILD / parent_spec).resolve()
        relative = CHILD.resolve().relative_to(root).as_posix()
        if relative == '.' or relative.startswith('../'):
            raise ValueError('child is not under parent')
        marker = (root / '.manager-mode' / 'INSTALL_MARKER')
        if not marker.is_file() or marker.read_text(encoding='utf-8').strip() != 'ai-manager-harness-v1.0':
            raise ValueError('parent harness is missing')
        registry = json.loads((root / '.manager-mode' / 'bridges.json').read_text(encoding='utf-8'))
        if relative not in registry.get('children', []):
            raise ValueError('child bridge not registered in parent harness')
        runner = root / '.manager-mode' / 'scripts' / 'harness.py'
        if not runner.is_file():
            raise ValueError('parent harness runtime is missing')
    except (OSError, ValueError, KeyError, TypeError, UnicodeError) as exc:
        raise RuntimeError(f'Parent AI Manager Harness unavailable: {exc}') from exc
    return root, cfg


def main(args: list[str]) -> int:
    try:
        root, _config = locate()
    except RuntimeError as exc:
        print(f'BRIDGE BLOCKED: {exc}', file=sys.stderr)
        return 3
    if args and args[0] == 'locate':
        print(json.dumps({'child': str(CHILD), 'parent': str(root)}, ensure_ascii=True, indent=2))
        return 0
    # The parent owns the contract, history, budgets and delivery gate.
    # The bridge only forwards explicit CLI commands.
    if '--root' in args:
        print('BRIDGE BLOCKED: --root is controlled by the bridge', file=sys.stderr)
        return 3
    runner = root / '.manager-mode/scripts/harness.py'
    try:
        return subprocess.call([sys.executable, '-B', str(runner), '--root', str(root), *args], cwd=CHILD)
    except OSError as exc:
        print(f'BRIDGE BLOCKED: {exc}', file=sys.stderr)
        return 3


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
