"""Persistent, auditable, project-local Build Plan and conservative DAG scheduler.

Plan data lives only in .manager-mode/plans, which is git-ignored by the
parent harness. This module never launches a worker by itself. It validates
that a job belongs to an APPROVED plan before the legacy runner delegates.

AUTO scheduling exposes up to two mutually nonconflicting READY tasks, but
actual execution remains one-at-a-time until independently audited per-worker
filesystem isolation and Antigravity log attribution are available.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Iterator

from gate import valid_relative_path, protected_path

TASK_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z')
ROOT_PLANS = '.manager-mode/plans'
STATUS_DONE = frozenset({'PASS', 'FAILED'})


class PlanError(RuntimeError):
    pass


def _time() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_id(value: Any, label: str) -> str:
    if not isinstance(value, str) or not TASK_RE.fullmatch(value):
        raise PlanError(f'{label} must be a simple 1-64 character identifier')
    return value


def _read_json(path: Path) -> dict[str, Any]:
    try:
        obj = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError) as exc:
        raise PlanError(f'Cannot read plan JSON at {path}: {exc}') from exc
    if not isinstance(obj, dict):
        raise PlanError('Expected a JSON object')
    return obj


def _digest(obj: dict[str, Any]) -> str:
    canonical = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def _atomic_write(path: Path, obj: Any) -> None:
    payload = json.dumps(obj, ensure_ascii=False, indent=2) + '\n'
    temp = path.with_name(path.name + '.tmp-' + os.urandom(5).hex())
    try:
        with temp.open('x', encoding='utf-8', newline='\n') as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def _validate_plan(root: Path, obj: dict[str, Any]) -> dict[str, Any]:
    if obj.get('schema') != 1:
        raise PlanError('Build Plan schema must be 1')
    pid = _safe_id(obj.get('id'), 'plan.id')
    if not isinstance(obj.get('title'), str) or not obj['title'].strip():
        raise PlanError('plan.title must be nonempty')
    if not isinstance(obj.get('goal'), str) or not obj['goal'].strip():
        raise PlanError('plan.goal must be nonempty')
    tasks = obj.get('tasks')
    if not isinstance(tasks, list) or not tasks or len(tasks) > 100:
        raise PlanError('plan.tasks must contain 1-100 tasks')
    ids: set[str] = set()
    normalized: dict[str, dict[str, Any]] = {}
    for task in tasks:
        if not isinstance(task, dict):
            raise PlanError('Each task must be an object')
        tid = _safe_id(task.get('id'), 'task.id')
        if tid.casefold() in ids:
            raise PlanError(f'Duplicate task ID: {tid}')
        ids.add(tid.casefold())
        if not isinstance(task.get('title'), str) or not task['title'].strip():
            raise PlanError(f'{tid}: title required')
        depends = task.get('depends_on', [])
        if not isinstance(depends, list) or not all(isinstance(d, str) and TASK_RE.fullmatch(d) for d in depends):
            raise PlanError(f'{tid}: depends_on must contain simple task IDs')
        if len({d.casefold() for d in depends}) != len(depends) or tid.casefold() in {d.casefold() for d in depends}:
            raise PlanError(f'{tid}: duplicate/self dependencies')
        job = task.get('job')
        if not isinstance(job, str) or not job.startswith('.manager-mode/jobs/') or not job.endswith('.json') or not valid_relative_path(root, job):
            raise PlanError(f'{tid}: job must be a safe .manager-mode/jobs/*.json path')
        for name in ('allowed', 'expected'):
            paths = task.get(name)
            if not isinstance(paths, list) or not paths:
                raise PlanError(f'{tid}: {name} must list explicit paths')
            if any(not isinstance(p, str) or not valid_relative_path(root, p) or protected_path(p) for p in paths):
                raise PlanError(f'{tid}: unsafe/protected {name} path')
            if len({p.casefold() for p in paths}) != len(paths):
                raise PlanError(f'{tid}: duplicate {name} path')
        if not {p.casefold() for p in task['expected']}.issubset({p.casefold() for p in task['allowed']}):
            raise PlanError(f'{tid}: expected must be within allowed')
        normalized[tid] = task
    for tid, task in normalized.items():
        for dep in task.get('depends_on', []):
            if dep not in normalized:
                raise PlanError(f'{tid}: unknown dependency {dep}')
    visiting: set[str] = set()
    visited: set[str] = set()
    def visit(node: str) -> None:
        if node in visiting:
            raise PlanError('Dependency cycle detected at ' + node)
        if node in visited:
            return
        visiting.add(node)
        for dep in normalized[node].get('depends_on', []):
            visit(dep)
        visiting.remove(node)
        visited.add(node)
    for tid in normalized:
        visit(tid)
    return obj


def _directory(root: Path, plan_id: str) -> Path:
    pid = _safe_id(plan_id, 'plan ID')
    return root / ROOT_PLANS / pid


def _load(root: Path, plan_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    directory = _directory(root, plan_id)
    plan = _read_json(directory / 'plan.json')
    state = _read_json(directory / 'state.json')
    _validate_plan(root, plan)
    if plan['id'] != plan_id or state.get('id') != plan_id:
        raise PlanError('Mismatched plan identity')
    expected_ids = {t['id'] for t in plan['tasks']}
    if set(state.get('tasks', {})) != expected_ids:
        raise PlanError('Plan/state task mismatch; refusing execution')
    if state.get('approved_hash') and state['approved_hash'] != _digest(plan):
        raise PlanError('Approved plan changed without reapproval; refusing execution')
    return plan, state


def _states(plan: dict[str, Any], state: dict[str, Any]) -> dict[str, str]:
    outcomes: dict[str, str] = {}
    for task in plan['tasks']:
        tid = task['id']
        raw = state['tasks'][tid]
        if raw in ('PASS', 'FAILED', 'RUNNING'):
            outcomes[tid] = raw
        elif not state.get('approved_hash'):
            outcomes[tid] = 'DRAFT'
        elif all(state['tasks'][d] == 'PASS' for d in task.get('depends_on', [])):
            outcomes[tid] = 'READY'
        else:
            outcomes[tid] = 'BLOCKED'
    return outcomes


def _depths(plan: dict[str, Any]) -> dict[str, int]:
    children: dict[str, list[str]] = {t['id']: [] for t in plan['tasks']}
    for task in plan['tasks']:
        for d in task.get('depends_on', []):
            children[d].append(task['id'])
    cache: dict[str, int] = {}
    def walk(tid: str) -> int:
        if tid not in cache:
            cache[tid] = 1 + max((walk(child) for child in children[tid]), default=0)
        return cache[tid]
    return {tid: walk(tid) for tid in children}


def schedule(plan: dict[str, Any], state: dict[str, Any], *, max_workers: int = 2) -> dict[str, Any]:
    """Deterministic critical-path-first scheduling with write-scope conflicts."""
    if max_workers not in (1, 2):
        raise PlanError('max_workers must be 1 or 2 for supervised pilot')
    statuses = _states(plan, state)
    depths = _depths(plan)
    candidates = sorted((t for t in plan['tasks'] if statuses[t['id']] == 'READY'),
                        key=lambda t: (-depths[t['id']], t['id']))
    selected: list[dict[str, Any]] = []
    taken: set[str] = set()
    excluded: list[dict[str, str]] = []
    for task in candidates:
        scope = {p.casefold() for p in task['allowed']}
        if taken & scope:
            excluded.append({'id': task['id'], 'reason': 'WRITE_SCOPE_CONFLICT'})
        elif len(selected) < max_workers:
            selected.append(task)
            taken.update(scope)
        else:
            excluded.append({'id': task['id'], 'reason': 'CAPACITY_LIMIT'})
    return {
        'plan_id': plan['id'], 'approved': bool(state.get('approved_hash')),
        'statuses': statuses,
        'ready': [t['id'] for t in candidates],
        'parallel_candidates': [t['id'] for t in selected],
        'deferred': excluded,
        'execution_policy': 'SERIAL_SAFE_FALLBACK',
        'reason': 'Real Antigravity concurrent writes/log attribution are not yet safely isolated. Each launch is separately approved.',
        'max_parallel_candidates': max_workers,
        'next_to_execute': selected[0]['id'] if selected else None,
    }


def _render(root: Path, plan: dict[str, Any], state: dict[str, Any]) -> None:
    state_view = _states(plan, state)
    content = [f'# Build Plan — {plan["title"]}', '',
               f'**ID:** `{plan["id"]}`  ',
               f'**Revision:** {state["revision"]}  ',
               f'**Approval:** {"APPROVED" if state.get("approved_hash") else "AWAITING USER APPROVAL"}  ',
               f'**Goal:** {plan["goal"]}', '',
               '| Task | Work | Depends on | Status |',
               '|---|---|---|---|']
    for task in plan['tasks']:
        title = task['title'].replace('|', '\\|').replace('\n', ' ')
        deps = ', '.join(task.get('depends_on', [])) or '—'
        content.append(f'| `{task["id"]}` | {title} | {deps} | **{state_view[task["id"]]}** |')
    passed = sum(s == 'PASS' for s in state_view.values())
    content += ['', f'**Progress:** {passed}/{len(plan["tasks"])} tasks PASS.', '',
                '## Instructions',
                'This is a generated view. Edit the draft JSON and use `plan revise` for scope changes. '
                'Do not edit this Markdown to approve work.',
                'A plan approval does NOT grant tool execution permissions.', '']
    path = _directory(root, plan['id']) / 'BUILD_PLAN.md'
    path.write_text('\n'.join(content), encoding='utf-8')


def create(root: Path, draft_path: str) -> dict[str, Any]:
    path = Path(draft_path)
    if not path.is_absolute():
        path = root / path
    if not path.is_file():
        raise PlanError(f'Plan draft not found: {path}')
    plan = _validate_plan(root, _read_json(path))
    directory = _directory(root, plan['id'])
    if directory.exists():
        raise PlanError('Plan already exists. Use plan revise; never overwrite an approved plan')
    directory.mkdir(parents=True, exist_ok=False)
    state = {'id': plan['id'], 'revision': 1, 'approved_hash': None,
             'tasks': {t['id']: 'PENDING' for t in plan['tasks']},
             'events': [{'at': _time(), 'action': 'CREATED'}]}
    _atomic_write(directory / 'plan.json', plan)
    _atomic_write(directory / 'state.json', state)
    _render(root, plan, state)
    return {'plan_id': plan['id'], 'status': 'AWAITING_USER_APPROVAL',
            'view': str(directory / 'BUILD_PLAN.md')}


def approve(root: Path, plan_id: str, *, confirmed: bool) -> dict[str, Any]:
    if not confirmed:
        raise PlanError('Explicit --confirm-user-approved required; plan approval is not tool approval')
    plan, state = _load(root, plan_id)
    if state.get('approved_hash'):
        raise PlanError('Already approved. Do not silently approve a revised plan')
    state['approved_hash'] = _digest(plan)
    state['events'].append({'at': _time(), 'action': 'APPROVED', 'revision': state['revision']})
    _atomic_write(_directory(root, plan_id) / 'state.json', state)
    _render(root, plan, state)
    return {'plan_id': plan_id, 'approved': True, 'revision': state['revision'],
            'warning': 'Model instruction to approve is not evidence of human consent. Manager must call only after explicit chat approval.'}


def revise(root: Path, plan_id: str, file: str) -> dict[str, Any]:
    old, state = _load(root, plan_id)
    proposed_path = Path(file)
    if not proposed_path.is_absolute():
        proposed_path = root / proposed_path
    new = _validate_plan(root, _read_json(proposed_path))
    if new['id'] != plan_id:
        raise PlanError('Cannot change plan ID during revision')
    previous = {t['id']: t for t in old['tasks']}
    future = {t['id']: t for t in new['tasks']}
    for tid, status in state['tasks'].items():
        if status == 'RUNNING':
            raise PlanError('Cannot revise while task is RUNNING')
        if status == 'PASS' and previous[tid] != future.get(tid):
            raise PlanError(f'Cannot rewrite completed task {tid}; add a new follow-up task')
        if status == 'PASS' and tid not in future:
            raise PlanError(f'Cannot delete completed task {tid}')
    directory = _directory(root, plan_id)
    backup = directory / ('plan.rev' + str(state['revision']) + '.json')
    if backup.exists():
        raise PlanError('Previous revision backup already exists')
    _atomic_write(backup, old)
    state['revision'] += 1
    state['approved_hash'] = None
    state['tasks'] = {tid: state['tasks'].get(tid, 'PENDING') for tid in future}
    state['events'].append({'at': _time(), 'action': 'REVISED_REQUIRES_APPROVAL', 'revision': state['revision']})
    _atomic_write(directory / 'plan.json', new)
    _atomic_write(directory / 'state.json', state)
    _render(root, new, state)
    return {'plan_id': plan_id, 'revision': state['revision'], 'status': 'AWAITING_USER_APPROVAL'}


def describe(root: Path, plan_id: str, *, max_workers: int = 2) -> dict[str, Any]:
    plan, state = _load(root, plan_id)
    return {'plan': plan, 'revision': state['revision'], 'approval': 'APPROVED' if state.get('approved_hash') else 'AWAITING_USER_APPROVAL',
            'schedule': schedule(plan, state, max_workers=max_workers),
            'markdown': str(_directory(root, plan_id) / 'BUILD_PLAN.md')}


def _all_plans(root: Path) -> list[str]:
    directory = root / ROOT_PLANS
    if not directory.is_dir():
        return []
    return sorted(p.name for p in directory.iterdir() if p.is_dir() and (p / 'plan.json').is_file())


def check_job(root: Path, job_path: str, job: dict[str, Any]) -> tuple[str, str] | None:
    """Return owning plan and task if applicable; fail closed when any plan exists."""
    plan_ids = _all_plans(root)
    if not plan_ids:
        return None   # Preserve v1.0.x standalone-job behavior until plans are created.
    normalized = job_path.replace('\\', '/')
    owners: list[tuple[str, str, dict[str, Any], dict[str, Any]]] = []
    for pid in plan_ids:
        plan, state = _load(root, pid)
        for task in plan['tasks']:
            if normalized.casefold() == task['job'].casefold():
                owners.append((pid, task['id'], task, state))
    if not owners:
        raise PlanError('An active Build Plan exists; standalone job is not in any plan. Revise plan or use a new project')
    if len(owners) != 1:
        raise PlanError('Job belongs to multiple plans; ambiguous owner')
    pid, tid, task, state = owners[0]
    plan, _ = _load(root, pid)
    statuses = _states(plan, state)
    if statuses[tid] != 'READY':
        raise PlanError(f'Task {tid} not READY (current: {statuses[tid]}); check approval/dependencies')
    if job.get('id') != tid:
        raise PlanError(f'Job ID must equal planned task ID: {tid}')
    for field in ('allowed', 'expected'):
        requested = {p.casefold() for p in job[field]}
        approved = {p.casefold() for p in task[field]}
        if not requested.issubset(approved):
            raise PlanError(f'Task {tid} {field} exceeds approved plan scope')
    return pid, tid


def mark_running(root: Path, owner: tuple[str, str]) -> None:
    pid, tid = owner
    plan, state = _load(root, pid)
    if _states(plan, state)[tid] != 'READY':
        raise PlanError(f'Task {tid} is no longer READY')
    state['tasks'][tid] = 'RUNNING'
    state['events'].append({'at': _time(), 'action': 'RUNNING', 'task': tid})
    _atomic_write(_directory(root, pid) / 'state.json', state)
    _render(root, plan, state)


def finish(root: Path, owner: tuple[str, str], result: str, run_path: str | None) -> None:
    pid, tid = owner
    plan, state = _load(root, pid)
    if state['tasks'][tid] != 'RUNNING':
        raise PlanError('Cannot finish task that was not RUNNING')
    state['tasks'][tid] = 'PASS' if result == 'PASS' else 'FAILED'
    state['events'].append({'at': _time(), 'action': state['tasks'][tid], 'task': tid, 'run': run_path})
    _atomic_write(_directory(root, pid) / 'state.json', state)
    _render(root, plan, state)


def recover_failure(root: Path, plan_id: str, task_id: str, *, confirmed: bool) -> dict[str, Any]:
    if not confirmed:
        raise PlanError('Explicit --confirm-reviewed required before resetting a failed/interrupted task')
    plan, state = _load(root, plan_id)
    if task_id not in state['tasks'] or state['tasks'][task_id] not in ('FAILED', 'RUNNING'):
        raise PlanError('Only FAILED/RUNNING tasks can be reset')
    prior = state['tasks'][task_id]
    state['tasks'][task_id] = 'PENDING'
    state['events'].append({'at': _time(), 'action': 'RESET_AFTER_REVIEW', 'task': task_id, 'prior': prior})
    _atomic_write(_directory(root, plan_id) / 'state.json', state)
    _render(root, plan, state)
    return {'plan_id': plan_id, 'task': task_id, 'reset': True, 'warning': 'Review run evidence and ensure no process is running before reset'}


@contextmanager
def runner_lock(root: Path) -> Iterator[None]:
    """Fail closed on two concurrent writers. Crashed lock requires manual inspection."""
    directory = root / '.manager-mode/locks'
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / 'worker-execution.lock'
    try:
        with lock.open('x', encoding='utf-8') as handle:
            handle.write(json.dumps({'pid': os.getpid(), 'created_utc': _time()}))
    except FileExistsError as exc:
        raise PlanError('Another worker run or interrupted lock exists. Inspect running processes and lock before recovery') from exc
    try:
        yield
    finally:
        if lock.exists():
            lock.unlink()
