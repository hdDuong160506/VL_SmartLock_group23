# AI Manager Harness 1.1.1 — Planning & Supervised Orchestration

Project-scoped Codex Manager + Antigravity Worker harness. Extends v1.0.4 without changing the installed Smart Lock application code. Requires Python 3.13 (tests exercised on 3.13), Codex Extension, and authenticated `agy` CLI for real worker execution.

## New in v1.1

- User-viewable generated Build Plan Markdown plus machine-readable, versioned JSON.
- Explicit user-approval checkpoint for initial plans and revised plans.
- Safe DAG validation, dependency blocking, critical-path-aware scheduling and two independent **parallel candidates**.
- Approved task envelope: worker's `expected`/`allowed` paths cannot exceed approved plan; unplanned jobs are blocked once a plan exists.
- Run outcomes from actual Delivery Gate and tests update plan task status; failures block downstream tasks.
- Global worker execution lock; no concurrent Antigravity calls until isolated workspaces and reliable log correlation are validated.
- Child Bridge instructions updated in place when upgrading an existing v1.0.4 project.
- Git Isolation and pre-existing personal instructions preserved.

**Not implemented:** Actual simultaneous worker execution, automatic switching between provider APIs, autonomous AI planning without Codex, cryptographically attested user approval, production-grade CI security enforcement.

Read `QUICKSTART_VI.md` for the Windows Smart Lock directory, upgrade commands and normal chat workflow. The bundled `.manager-mode/plans/EXAMPLE.json` is an **example**, not a ready-to-run Smart Lock plan. Codex must inspect the real source before authoring tasks.

The CLI surface in parent or forwarded through child Bridge:

```text
harness.py plan create --file <json>
harness.py plan show --id <id>
harness.py plan approve --id <id> --confirm-user-approved
harness.py plan next --id <id>
harness.py plan run-next --id <id> [--execute]
harness.py plan revise --id <id> --file <json>
harness.py plan recover --id <id> --task <task> --confirm-reviewed
```

The model's invocation of the confirmation flag is not independent proof of authorization; Codex must first receive the user's explicit approval. Each worker call also remains subject to tool approval, local permissions and existing Git guard checks.
