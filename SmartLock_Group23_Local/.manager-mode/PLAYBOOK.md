# Codex Manager Playbook — Portable v1.0.4

## Mission

Codex owns requirements, architecture, decomposition, tests, evidence and final acceptance. Antigravity (`agy`) is the implementation worker. When a user says simply “build a web game”, treat it as a project request; the user need not name roles. On non-programming questions answer normally without calling the worker.

## New folder onboarding (always)

1. Inspect project root, local instructions, Git status, current files, toolchain, build and tests. Do not assume a language/framework.
2. Run `python .manager-mode/scripts/harness.py doctor`. If `agy` is absent/unauthenticated or model unavailable, report it and do not claim to have delegated.
3. Inspect `.manager-mode/config.json`: `worker_argv`, optional `model`, call budgets. On the user machine, run `agy models` only if needed and permitted; do not assume a model slug is available.
4. Consider whether the task can be split into independently testable milestones. For substantive changes, outline the plan briefly.
5. Prepare test expectations first. Use temporary directories/database files and make tests independent from user data.

## Delegation contract

For each milestone, create `.manager-mode/jobs/<unique-task-id>.json` with:
- `id`: unique ASCII ID (used for per-task call budget).
- `spec`: clear behavior and error cases. Not a role prompt.
- `expected`: exact relative output files that MUST change.
- `allowed`: exact relative file paths worker may change (subset restriction).
- `context_files`: existing source files whose contents the runner should include in headless worker prompt; keep small and exclude secrets.
- `tests`: nonempty list of argument arrays, for example `[["python","-m","unittest","discover","-s","tests","-v"]]`.
- `model`: optional null/slug, confirmed locally. Avoid hardcoded provider assumptions.

**Important:** Headless worker is instructed not to inspect directories or run shell. Manager must supply any necessary existing code through `context_files` and sufficient spec. For broad edits, delegate several small milestones instead of one giant prompt. Expected files must be edited using native Edit, and tests must be authored by Manager before delegation where possible.

## Required executable workflow

1. `python .manager-mode/scripts/harness.py preview --job .manager-mode/jobs/<id>.json`
2. Review the preview, allowed file paths, test argv, potential external cost, and approval needs.
3. Request normal user/environment approval when needed; never bypass it.
4. `python .manager-mode/scripts/harness.py run --job .manager-mode/jobs/<id>.json --execute`
5. Runtime: snapshots project → launches **one** `agy -p ... --mode accept-edits --output-format json` → captures stdout/stderr/log Edit → checks gate → **only after ACCEPT** runs required tests → checks for unexpected test-created files → saves run folder.
6. Inspect `.manager-mode/runs/<run>/record.json` and associated test logs. `PASS` means delivery+listed test commands passed, not that the whole application is production-ready.
7. Independently review functionality and edge cases. If failure, investigate evidence and issue a repair as a new approved call, never silently patch tests or worker-owned source.
8. Report evidence: task ID, files, gate decision, tests, remaining limitations, next milestone.

## Gate behavior

- **Reject:** invalid/contradictory JSON, nonzero exit, tool denial, unverified Edit log, missing/unchanged/wrong-hash artifact, unsafe path, edited test/policy, changes outside allowed list, excessive budget.
- **Accept delivery:** exactly listed expected files change, allowed files only, log Edit approved, two JSON success states, real SHA-256 verified.
- **Task PASS:** delivery ACCEPT plus required test argv pass with no unexpected post-test source changes.

Gate is fail-closed on ambiguous/missing logs. CLI log correlation uses a single changed log-file heuristic, not a cryptographic per-session ID proof. Snapshot ignores common generated/cache directories; this is NOT OS-level containment. In sensitive work, use Git review, backups, OS permission boundaries, CI and explicit approvals.

## Recovery and continuity

- Status: `python .manager-mode/scripts/harness.py status`
- History: `.manager-mode/runs/<run-id>/` retains job, before/after SHA-256, stdout, stderr, edit evidence, delivery verdict, and tests. It is gitignored by default.
- The runner records a call before launch so interrupted calls count toward the configured budget; examine incomplete history before retrying.
- Never automatically continue into an unrelated task or publish/deploy without authorization.
- If `TESTS_FAILED`, inspect report and write a new repair job with its own scope and tests. Do not claim the gate accepted an application, only an artifact delivery.

## Adapting to different projects

- Existing Python project: unittest/pytest.
- JS/TS: existing `npm test`/build scripts; examine package scripts before trusting them.
- C++/Go/Rust: explicit compiler and test argv, with approval.
- Empty project: first prepare a minimal test harness and project conventions, then delegate implementation.
- Pure advice, explanation, or documentation not involving implementation: respond directly unless user requests delegation.

No extra roles or paid APIs are required. If the user asks for multiple worker providers, add explicit adapters + tests first; this version contains ONE Antigravity worker adapter.

**History portability:** `run_dir` and test log references are project-relative in new records; `status` derives current absolute paths from run folders. Upgrade legacy v1.0 installations with `install.py upgrade --target <current-project>` from the v1.0.1 kit.

## Git isolation — mandatory

The installer manages Git-local `info/exclude` patterns and installs repo-local `pre-commit` + `pre-push` hooks, without touching `.gitignore` tracked by users. The hooks reject harness source paths and `AGENTS.md` containing the harness marker. `harness.py doctor` and `git-check` report whether these protections are installed; delegated execution is blocked when Git is present but protections are missing.

- For a repository created after installation, use `python install.py git-protect --target <project>` from the extracted kit (or bundled `installer_core.git_protect`), then run `git-check`. Do not initialize Git without user approval.
- Before ANY stage/commit/push: inspect the status and staged file list, and exclude Harness. Do not use `git add -f`, `--no-verify`, `core.hooksPath` overrides or equivalent bypass.
- If user-provided hooks or tracked harness files exist, stop and ask for an explicit, safe integration path. Do not overwrite hooks, delete Git history or untrack files without specific approval.
- A local hook can be bypassed deliberately or omitted on another machine; only remote-side rules can enforce universal protection.


## Child IDE workspace / separate build root

- `Workspace Root` is the parent folder that owns `.manager-mode/`, state, task contracts and Git isolation.
- `Build Root` can be a nested child (PlatformIO `firmware/`, JS `frontend/`, etc.). Install a lightweight Bridge there with `install.py bridge-install --target <parent> --child <path>`, not a second Harness. In VS Code opened only on the child, the local `AGENTS.md` triggers Codex Manager.
- From child, `py -3 .manager-bridge/bridge.py locate|doctor|preview|run|status` forwards to the parent. Approval and environment workspace permission still apply.
- All `expected`, `allowed` and `context_files` in job JSON are always relative to the parent root, e.g. `firmware/src/main.cpp`.
- Use job field `test_workdir: "firmware"` for a PlatformIO project and `tests: [["pio", "run"]]`; `pio` must be on the project test executable allowlist and on PATH. This changes only test CWD; Worker still writes from parent.
- Do not assume Git repo root == either Workspace Root or Build Root. Never publish Bridge files, Harness backups or parent policy; use `git-check` and review staging before commits.
- Parent uninstall refuses when child Bridges remain, to avoid dangling child instructions. Uninstall Bridges explicitly first.


## v1.1 Build Plan Workflow (mandatory for substantial multi-task requests)

1. Inspect the **actual current project** and its build roots before writing a plan; do not assume `firmware/src/main.cpp` or `node-red/` exists. Generate a JSON draft following `.manager-mode/plans/EXAMPLE.json` (all tasks have explicit approved `allowed` and `expected` paths, concrete job references and a dependency DAG). Include independent build/test acceptance criteria.
2. Call `harness.py plan create --file <draft>`; inspect `.manager-mode/plans/<id>/BUILD_PLAN.md` and show the user. Initial state is DRAFT. **Do not automatically approve.**
3. After the user explicitly approves the displayed revision, call `harness.py plan approve --id <id> --confirm-user-approved` (or the forwarded Bridge command). This flag records the Manager's assertion; it cannot verify a chat message cryptographically. Do not fabricate approval.
4. Use `harness.py plan next --id <id>` to find ready tasks and parallel candidates; it follows critical-path depth and checks write-scope conflict. `execution_policy=SERIAL_SAFE_FALLBACK` is intentional, not a suggestion to bypass it.
5. Write or inspect the selected task's approved job contract. Run `harness.py preview --job ...`; after normal per-call permission/approval, call `harness.py plan run-next --id <id> --execute` (ONE worker per command). The runner enforces plan approval, deps, approved scope, Delivery Gate, tests and serial lock. Status updates are automatic.
6. If a task fails, analyze logs and test evidence. `plan recover --id <id> --task <task-id> --confirm-reviewed` only after ensuring no worker is running and no lock remains. Each attempt consumes worker budget; do not retry blindly.
7. If requirements, architecture, task scope or dependencies change, propose a new draft and `plan revise --id ... --file ...`; the revision resets approval and requires the user again. Already-PASS task definitions cannot be silently modified.
8. Do not edit `state.json`, `approved_hash` or generated `BUILD_PLAN.md` directly. No plan approval overrides normal platform/OS sandbox prompts, test runner permissions or Git Isolation.

Current limit: v1.1 schedules up to two potential independent tasks but does **not** launch them concurrently. An actual parallel execution engine requires separate worker workspace/worktree, reliable per-session Edit log attribution, validated merge and post-merge tests. No claim of true parallel execution should be made until those are implemented and tested with the real CLI.
