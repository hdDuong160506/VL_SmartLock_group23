"""Project-scoped Codex manager -> Antigravity worker delivery harness.

Run from an installed project root:
  python .manager-mode/scripts/harness.py doctor
  python .manager-mode/scripts/harness.py preview --job .manager-mode/jobs/example.json
  python .manager-mode/scripts/harness.py run --job .manager-mode/jobs/example.json --execute
  python .manager-mode/scripts/harness.py status

No paid service or worker call occurs without `run --execute`.
This runner constrains *its own acceptance*, not the worker's operating-system permissions.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from gate import evaluate_delivery, snapshot, protected_path, valid_relative_path
import git_guard
import plan_engine

VERSION = '1.1.1'
RUNNER_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LOGS = Path.home() / '.gemini' / 'antigravity-cli' / 'log'
RUN_STATES = ('RUNNING', 'DELIVERY_REJECTED', 'TESTS_FAILED', 'PASS', 'BLOCKED')


class HarnessError(Exception):
    pass


def _json_object(path: Path) -> dict[str, Any]:
    try:
        obj = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, ValueError) as exc:
        raise HarnessError(f'Cannot read JSON {path}: {exc}') from exc
    if not isinstance(obj, dict):
        raise HarnessError(f'Expected a JSON object in {path}')
    return obj


def _root_from_argument(value: str | None) -> Path:
    if value is not None:
        return Path(value).resolve()
    # Direct parent runtime invoked from nested editor folder: locate its owner.
    for location in (Path.cwd(), *Path.cwd().parents):
        if (location / '.manager-mode/config.json').is_file() and (location / '.manager-mode/INSTALL_MARKER').is_file():
            return location.resolve()
    return Path.cwd().resolve()


def _config(root: Path) -> dict[str, Any]:
    path = root / '.manager-mode' / 'config.json'
    if not path.is_file():
        raise HarnessError('Not installed in this project: .manager-mode/config.json missing')
    cfg = _json_object(path)
    if not isinstance(cfg.get('worker_argv'), list) or not cfg['worker_argv'] or not all(
        isinstance(x, str) and x for x in cfg['worker_argv']
    ):
        raise HarnessError('config.worker_argv must be a nonempty list of executable and arguments')
    return cfg


def _within(root: Path, p: Path) -> bool:
    try:
        return p.resolve().is_relative_to(root)
    except (OSError, ValueError):
        return False


def _path_inside(root: Path, value: str, what: str) -> Path:
    if not valid_relative_path(root, value):
        raise HarnessError(f'Unsafe {what} path: {value}')
    return root / value


def _validate_job(root: Path, job_path: str, cfg: dict[str, Any]) -> dict[str, Any]:
    file = _path_inside(root, job_path, 'job')
    job = _json_object(file)
    task = job.get('id')
    if not isinstance(task, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}', task):
        raise HarnessError('job.id must be a simple 1-64 character task ID')
    spec = job.get('spec')
    if not isinstance(spec, str) or not spec.strip():
        raise HarnessError('job.spec must be nonempty written implementation instructions')
    expected, allowed, contexts = job.get('expected'), job.get('allowed'), job.get('context_files', [])
    for field, values in [('expected', expected), ('allowed', allowed), ('context_files', contexts)]:
        if not isinstance(values, list) or (field != 'context_files' and not values):
            raise HarnessError(f'job.{field} must be a {"nonempty " if field != "context_files" else ""}list')
        if not all(isinstance(v, str) and valid_relative_path(root, v) for v in values):
            raise HarnessError(f'job.{field} contains an unsafe path')
        if len({v.casefold() for v in values}) != len(values):
            raise HarnessError(f'job.{field} contains duplicate paths')
    if any(protected_path(p) for p in expected + allowed):
        raise HarnessError('Worker may not edit tests, AGENTS.md or harness policy files')
    if not {p.casefold() for p in expected}.issubset({p.casefold() for p in allowed}):
        raise HarnessError('job.expected must be a subset of job.allowed')
    for p in contexts:
        f = root / p
        if not f.is_file():
            raise HarnessError(f'Missing context file: {p}')
        if f.stat().st_size > 50000:
            raise HarnessError(f'Context file too large (>50 KB): {p}; curate smaller context')
    test_workdir = job.get('test_workdir', '.')
    if not isinstance(test_workdir, str) or not valid_relative_path(root, test_workdir):
        # '.' is a safe sentinel for the project root, despite the file-path validator.
        if test_workdir != '.':
            raise HarnessError('job.test_workdir must be a safe path inside project root')
    if test_workdir != '.' and not (root / test_workdir).is_dir():
        raise HarnessError(f'job.test_workdir does not exist: {test_workdir}')
    # Do not accept shell strings: an individual executable/argv is required for each test.
    tests = job.get('tests', [])
    if not isinstance(tests, list) or not all(
        isinstance(cmd, list) and cmd and all(isinstance(a, str) and a for a in cmd)
        for cmd in tests
    ):
        raise HarnessError('job.tests must be a list of argv lists, never shell commands')
    if cfg.get('require_tests', True) and not tests:
        raise HarnessError('This project requires independent tests in job.tests before worker execution')
    allowed_exe = cfg.get('test_executables', ['python', 'py', 'node', 'npm', 'npx', 'pytest', 'uv', 'cargo', 'go', 'dotnet', 'pio', 'platformio'])
    if not isinstance(allowed_exe, list):
        raise HarnessError('config.test_executables must be a list')
    for cmd in tests:
        binary = Path(cmd[0]).name.casefold().removesuffix('.exe')
        if binary not in {e.casefold() for e in allowed_exe}:
            raise HarnessError(f'Test executable {cmd[0]!r} not in allowlist; review and configure explicitly')
    model = job.get('model', cfg.get('model'))
    if model is not None and (not isinstance(model, str) or not model.strip()):
        raise HarnessError('job.model must be a nonempty string or null')
    # Do not automatically send large source trees; manager chooses exact context_files.
    if len(spec) > int(cfg.get('max_spec_chars', 30000)):
        raise HarnessError('Job spec exceeds max_spec_chars')
    return job


def _worker_prompt(root: Path, job: dict[str, Any]) -> str:
    expected, allowed = job['expected'], job['allowed']
    parts = [
        'WORKER TASK. You are Antigravity, the implementation worker. Codex is the manager.',
        'Allowed WRITE paths (relative to current project root): ' + json.dumps(allowed),
        'REQUIRED changed files: ' + json.dumps(expected),
        'Only edit listed paths. Do not modify tests, AGENTS.md, harness policy, or other files.',
        'Use your native Edit tool to write. In this headless call do not use Bash, PowerShell, shell, or directory discovery.',
        'The manager will run tests independently. If any tool is denied, state failure; never fabricate a success.',
        'Output one JSON object (no prose / markdown fences):',
        json.dumps({'status': 'SUCCESS', 'files': expected}),
        'OR:',
        json.dumps({'status': 'FAIL', 'files': [], 'reason': 'explain what blocked you'}),
        'REQUIREMENTS:', job['spec'],
    ]
    for rel in job.get('context_files', []):
        try:
            context = (root / rel).read_text(encoding='utf-8')
        except UnicodeDecodeError as exc:
            raise HarnessError(
                f'Context file {rel!r} is not valid UTF-8. No worker was called. '
                'Provide a UTF-8 copy or explicitly convert a backed-up original.'
            ) from exc
        parts += [f'READ-ONLY CONTEXT FILE: {rel}', '```', context, '```']
    return '\n\n'.join(parts)


def _worker_cmd(cfg: dict[str, Any], job: dict[str, Any], prompt: str) -> list[str]:
    cmd = [*cfg['worker_argv'], '-p', prompt,
           '--mode', str(cfg.get('mode') or 'accept-edits'), '--output-format', 'json']
    model = job.get('model', cfg.get('model'))
    if model:
        cmd.extend(['--model', model])
    return cmd


def _child_environment() -> dict[str, str]:
    """Use a UTF-8 protocol for child Python tools without changing user settings."""
    return {**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONUTF8': '1'}


def _log_states(folder: Path) -> dict[Path, tuple[int, int]]:
    if not folder.is_dir():
        return {}
    found: dict[Path, tuple[int, int]] = {}
    for p in folder.glob('cli-*.log'):
        try:
            st = p.stat()
            found[p] = (st.st_size, st.st_mtime_ns)
        except OSError:
            pass
    return found


def _log_evidence(folder: Path, before: dict[Path, tuple[int, int]]) -> dict[str, Any]:
    updated = [p for p, st in _log_states(folder).items() if before.get(p) != st]
    if len(updated) != 1:
        return {'log_correlated': False, 'approved_edit': False, 'denied': False,
                'candidates': [str(p) for p in updated],
                'note': 'Log correlation is heuristic; exactly one modified CLI log is required'}
    p = updated[0]
    text = p.read_text(encoding='utf-8', errors='replace')
    lower = text.casefold()
    approved = bool(re.search(r'auto-approving file write\s+["\']Edit["\']', text, flags=re.I)) and ('approved=true' in lower)
    denied = any(t in lower for t in ('soft-denying tool confirmation', 'approved=false', 'user denied permission', 'tool denied'))
    return {'log_correlated': True, 'approved_edit': approved, 'denied': denied, 'log_file': str(p),
            'note': 'Heuristic log uniqueness, not cryptographic session attribution'}


def _safe_run_id(task: str) -> str:
    return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + task + '-' + uuid.uuid4().hex[:8]


def _write_json(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')


def _history(root: Path) -> list[dict[str, Any]]:
    folder = root / '.manager-mode' / 'runs'
    history: list[dict[str, Any]] = []
    if not folder.exists():
        return []
    for p in sorted(folder.glob('*/record.json')):
        history.append(_json_object(p))
    return history


def _limits(root: Path, cfg: dict[str, Any], job: dict[str, Any]) -> None:
    history = _history(root)
    for key, count in [('max_calls_per_project', len(history)),
                       ('max_calls_per_task', sum(r.get('task_id') == job['id'] for r in history))]:
        limit = cfg.get(key)
        if limit is not None and count >= int(limit):
            raise HarnessError(f'{key} budget exhausted: {count}/{limit}; request new explicit approval/budget')



def _bridge_protection(root: Path) -> dict[str, dict[str, Any]]:
    registry = root / '.manager-mode/bridges.json'
    if not registry.is_file():
        return {}
    obj = _json_object(registry)
    children = obj.get('children', [])
    if not isinstance(children, list) or not all(isinstance(v, str) and valid_relative_path(root, v) for v in children):
        raise HarnessError('Invalid bridge registry; no worker calls permitted')
    report = {}
    for rel in children:
        child = root / rel
        if not (child / '.manager-bridge/INSTALL_MARKER').is_file():
            report[rel] = {'protected': False, 'reason': 'bridge marker missing'}
        else:
            report[rel] = git_guard.status_bridge(root, child)
    return report


def doctor(root: Path) -> int:
    cfg = _config(root)
    executable = cfg['worker_argv'][0]
    available = bool(shutil.which(executable) or Path(executable).is_file())
    git_info = git_guard.status(root)
    bridge_info = _bridge_protection(root)
    info = {
        'git_isolation': git_info, 'bridge_git_isolation': bridge_info,
        'harness': VERSION, 'project': str(root), 'python': sys.version.split()[0],
        'config': 'OK', 'agents': (root / 'AGENTS.md').is_file(),
        'worker_command': executable, 'worker_found': available,
        'model': cfg.get('model') or 'CLI default (select model available on local machine)',
        'runs': len(_history(root)), 'requires_tests': cfg.get('require_tests', True),
        'build_plans': plan_engine._all_plans(root),
        'scheduler': {'mode': 'auto', 'max_parallel_candidates': 2, 'worker_execution': 'serial_safe_fallback'},
        'bridges': _json_object(root / '.manager-mode/bridges.json').get('children', []) if (root / '.manager-mode/bridges.json').is_file() else [],
        'next': 'If worker_found=false, install/authenticate agy, then run agy models',
    }
    print(json.dumps(info, ensure_ascii=True, indent=2))
    return 0 if info['agents'] and available and git_info.get('protected') is not False and all(b.get('protected') is not False for b in bridge_info.values()) else 3


def preview(root: Path, job_path: str) -> int:
    cfg = _config(root)
    job = _validate_job(root, job_path, cfg)
    prompt = _worker_prompt(root, job)
    if len(prompt) > int(cfg.get('max_worker_prompt_chars', 24000)):
        raise HarnessError('Worker prompt is too long for reliable Windows CLI invocation; split into smaller tasks')
    cmd = _worker_cmd(cfg, job, prompt)
    _limits(root, cfg, job)
    print(json.dumps({'dry_run': True, 'task_id': job['id'], 'project': str(root),
                      'worker_argv': [cmd[0], '-p', '<generated task prompt>', *cmd[3:]],
                      'expected': job['expected'], 'allowed': job['allowed'],
                      'context_files': job.get('context_files', []), 'tests': job.get('tests', []),
                      'test_workdir': job.get('test_workdir', '.'),
                      'prompt_characters': len(prompt),
                      'warning': 'Preview never calls a worker. Review intended file changes and test commands.'},
                     ensure_ascii=True, indent=2))
    return 0


def _execute_unlocked(root: Path, job_path: str, *, worker_argv_override: list[str] | None = None) -> int:
    protection = git_guard.status(root)
    if any(b.get('protected') is False for b in _bridge_protection(root).values()):
        raise HarnessError('Child Bridge Git isolation is not active; repair bridge protection before delegation')
    if protection.get('protected') is False:
        raise HarnessError('Git isolation not active; run install.py git-protect --target <project> and resolve tracked/hook conflicts before delegating')
    cfg = _config(root)
    job = _validate_job(root, job_path, cfg)
    _limits(root, cfg, job)
    prompt = _worker_prompt(root, job)
    if len(prompt) > int(cfg.get('max_worker_prompt_chars', 24000)):
        raise HarnessError('Worker prompt is too long for reliable Windows CLI invocation; split into smaller tasks')
    # Once a Build Plan exists, every delegated job must be in its APPROVED
    # scope and have all prerequisite tasks PASS. There is no legacy bypass.
    owner = plan_engine.check_job(root, job_path, job)
    cmd = _worker_cmd(cfg, job, prompt)
    if worker_argv_override is not None:  # test seam; cannot be used from command-line arguments
        cmd = [*worker_argv_override, *cmd[len(cfg['worker_argv']):]]
    if owner:
        plan_engine.mark_running(root, owner)
    folder = root / '.manager-mode' / 'runs' / _safe_run_id(job['id'])
    folder.mkdir(parents=True, exist_ok=False)
    record = {'task_id': job['id'], 'status': 'RUNNING', 'start_utc': datetime.now(timezone.utc).isoformat(),
              'expected': job['expected'], 'allowed': job['allowed'], 'job_file': job_path}
    _write_json(folder / 'record.json', record)
    _write_json(folder / 'job.json', job)
    before = snapshot(root)
    _write_json(folder / 'before.json', before)
    log_dir = Path(cfg['log_directory']).expanduser() if cfg.get('log_directory') else DEFAULT_LOGS
    old_logs = _log_states(log_dir)
    try:
        completed = subprocess.run(cmd, cwd=root, shell=False, capture_output=True,
                                   timeout=int(cfg.get('timeout_seconds', 1200)),
                                   text=True, encoding='utf-8', errors='replace',
                                   env=_child_environment())
        exit_code, stdout, stderr = completed.returncode, completed.stdout, completed.stderr
    except (OSError, subprocess.TimeoutExpired) as exc:
        exit_code, stdout, stderr = 127, '', str(exc)
    # Snapshot immediately after worker, before test modifications and report updates.
    after = snapshot(root)
    _write_json(folder / 'after.json', after)
    (folder / 'stdout.txt').write_text(stdout, encoding='utf-8')
    (folder / 'stderr.txt').write_text(stderr, encoding='utf-8')
    evidence = _log_evidence(log_dir, old_logs)
    _write_json(folder / 'evidence.json', evidence)
    verdict = evaluate_delivery(root=root, before=before, after=after,
                                expected=job['expected'], allowed=job['allowed'],
                                exit_code=exit_code, stdout=stdout, stderr=stderr, evidence=evidence)
    _write_json(folder / 'delivery.json', verdict)
    if verdict['decision'] != 'ACCEPT':
        record.update({'status': 'DELIVERY_REJECTED', 'exit_code': exit_code,
                       'delivery': verdict, 'run_dir': folder.relative_to(root).as_posix()})
        _write_json(folder / 'record.json', record)
        if owner:
            plan_engine.finish(root, owner, 'FAILED', folder.relative_to(root).as_posix())
        print(json.dumps(record, ensure_ascii=True, indent=2))
        return 2

    # Tests run only after delivery ACCEPT; tests may have side effects and must be reviewed before execute.
    test_results: list[dict[str, Any]] = []
    for index, test_cmd in enumerate(job.get('tests', []), 1):
        try:
            result = subprocess.run(test_cmd, cwd=root / job.get('test_workdir', '.'), shell=False, capture_output=True,
                                    timeout=int(cfg.get('test_timeout_seconds', 120)),
                                    text=True, encoding='utf-8', errors='replace',
                                   env=_child_environment())
            details = {'argv': test_cmd, 'cwd': job.get('test_workdir', '.'), 'exit_code': result.returncode,
                       'stdout': result.stdout, 'stderr': result.stderr}
        except (OSError, subprocess.TimeoutExpired) as exc:
            details = {'argv': test_cmd, 'cwd': job.get('test_workdir', '.'), 'exit_code': 127, 'stdout': '', 'stderr': str(exc)}
        _write_json(folder / f'test-{index:02d}.json', details)
        test_results.append({'argv': test_cmd, 'cwd': job.get('test_workdir', '.'), 'exit_code': details['exit_code'],
                             'log': (folder / f'test-{index:02d}.json').relative_to(root).as_posix()})
        if details['exit_code'] != 0:
            break
    # Tests should not change source or policy files; temporary caches are excluded from snapshots.
    post_tests = snapshot(root)
    _write_json(folder / 'post-tests.json', post_tests)
    unexpected = sorted(p for p in set(after) | set(post_tests) if after.get(p) != post_tests.get(p))
    success = len(test_results) == len(job['tests']) and all(t['exit_code'] == 0 for t in test_results) and not unexpected
    record.update({'status': 'PASS' if success else 'TESTS_FAILED', 'exit_code': exit_code,
                   'delivery': verdict, 'tests': test_results, 'post_test_changes': unexpected,
                   'run_dir': folder.relative_to(root).as_posix()})
    _write_json(folder / 'record.json', record)
    if owner:
        plan_engine.finish(root, owner, record['status'], folder.relative_to(root).as_posix())
    print(json.dumps(record, ensure_ascii=True, indent=2))
    return 0 if success else 4


def execute(root: Path, job_path: str, *, worker_argv_override: list[str] | None = None) -> int:
    # The shared Antigravity log evidence is not safe for concurrent calls.
    # A project-level OS file lock forces a conservative, auditable fallback.
    with plan_engine.runner_lock(root):
        return _execute_unlocked(root, job_path, worker_argv_override=worker_argv_override)


def status(root: Path) -> int:
    _config(root)
    records = _history(root)
    # Always resolve run directories from where the record actually lives. Legacy
    # v1.0 records stored absolute paths that become stale when a project moves.
    # Never trust persisted run_dir (or follow it) to locate project-local data.
    run_folder = root / '.manager-mode' / 'runs'
    current_runs = []
    for p in sorted(run_folder.glob('*/record.json')) if run_folder.exists() else []:
        r = _json_object(p)
        current_runs.append({'task_id': r.get('task_id'), 'status': r.get('status'),
                             'run_dir': str(p.parent.resolve())})
    print(json.dumps({'project': str(root), 'worker_calls': len(records),
                      'runs': current_runs}, ensure_ascii=True, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Portable project-scoped AI Manager Harness')
    parser.add_argument('--root', default='.', help='project root; default current directory')
    cmds = parser.add_subparsers(dest='command', required=True)
    cmds.add_parser('doctor', help='Check project install and worker PATH; no worker call')
    pv = cmds.add_parser('preview', help='Preview a job contract; no worker call')
    pv.add_argument('--job', required=True, help='relative path to a JSON job contract inside project')
    run = cmds.add_parser('run', help='Run one worker call, delivery gate, then tests')
    run.add_argument('--job', required=True)
    run.add_argument('--execute', action='store_true', help='Required opt-in; without it only preview')
    cmds.add_parser('status', help='Show project-local task history')
    cmds.add_parser('git-check', help='Check local Git isolation without modifying files')
    pl = cmds.add_parser('plan', help='Manage versioned, user-approved Build Plans')
    pc = pl.add_subparsers(dest='plan_command', required=True)
    pcreate = pc.add_parser('create', help='Validate and import a plan draft; never calls workers')
    pcreate.add_argument('--file', required=True)
    pshow = pc.add_parser('show', help='View plan and computed task statuses')
    pshow.add_argument('--id', required=True)
    papprove = pc.add_parser('approve', help='Record explicit user approval of current revision')
    papprove.add_argument('--id', required=True)
    papprove.add_argument('--confirm-user-approved', action='store_true')
    pnext = pc.add_parser('next', help='Show safe ready task groups; no worker calls')
    pnext.add_argument('--id', required=True)
    prun = pc.add_parser('run-next', help='Delegate ONE ready task through existing runner; explicit --execute required')
    prun.add_argument('--id', required=True)
    prun.add_argument('--execute', action='store_true')
    previse = pc.add_parser('revise', help='Propose a new plan revision; always revokes approval')
    previse.add_argument('--id', required=True)
    previse.add_argument('--file', required=True)
    preset = pc.add_parser('recover', help='Reset failed/interrupted task after evidence review')
    preset.add_argument('--id', required=True)
    preset.add_argument('--task', required=True)
    preset.add_argument('--confirm-reviewed', action='store_true')
    args = parser.parse_args(argv)
    root = _root_from_argument(args.root)
    try:
        if args.command == 'doctor': return doctor(root)
        if args.command == 'plan':
            c = args.plan_command
            if c == 'create': answer = plan_engine.create(root, args.file)
            elif c == 'show': answer = plan_engine.describe(root, args.id)
            elif c == 'next': answer = plan_engine.describe(root, args.id)['schedule']
            elif c == 'approve': answer = plan_engine.approve(root, args.id, confirmed=args.confirm_user_approved)
            elif c == 'revise': answer = plan_engine.revise(root, args.id, args.file)
            elif c == 'recover': answer = plan_engine.recover_failure(root, args.id, args.task, confirmed=args.confirm_reviewed)
            elif c == 'run-next':
                result = plan_engine.describe(root, args.id)['schedule']
                chosen = result['next_to_execute']
                if not chosen:
                    raise plan_engine.PlanError('No READY tasks in this plan')
                plan, _state = plan_engine._load(root, args.id)
                job = next(t['job'] for t in plan['tasks'] if t['id'] == chosen)
                if not args.execute:
                    answer = {'selected_task': chosen, 'plan_id': args.id, 'preview': True,
                              'schedule': result, 'job': job, 'next': 'Review the plan and run preview --job, then use plan run-next --execute with approval'}
                else:
                    return execute(root, job)
            else:
                raise plan_engine.PlanError('Unknown plan action')
            print(json.dumps(answer, ensure_ascii=True, indent=2))
            return 0
        if args.command == 'preview': return preview(root, args.job)
        if args.command == 'run':
            if not args.execute:
                return preview(root, args.job)
            return execute(root, args.job)
        if args.command == 'status': return status(root)
        if args.command == 'git-check':
            report = git_guard.status(root)
            print(json.dumps(report, ensure_ascii=True, indent=2))
            return 3 if report.get('protected') is False else 0
    except (HarnessError, plan_engine.PlanError) as exc:
        print('BLOCKED:', str(exc).encode(sys.stderr.encoding or 'utf-8', 'backslashreplace').decode(sys.stderr.encoding or 'utf-8'), file=sys.stderr)
        return 3
    return 3


if __name__ == '__main__':
    sys.exit(main())
