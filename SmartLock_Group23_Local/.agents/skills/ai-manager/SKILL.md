---
name: ai-manager
# Codex project-level AGENTS.md is the always-on activation mechanism.
description: Manage software implementation through project-local Antigravity delegation, enforced delivery checks, independent tests, and audit records. Useful for everyday build, debug, extend, and refactor requests without explicit role prompts.
---

Read root `AGENTS.md`, `.manager-mode/PLAYBOOK.md`, and `.manager-mode/config.json`. Act as Codex Manager. For worker-owned implementation, create a scoped job file using `.manager-mode/jobs/EXAMPLE.json`, run `harness.py preview`, and execute one `harness.py run --execute` using the host's normal approval workflow. This runner is responsible for snapshots, Antigravity CLI call, evidence verification, and running the test argv. Never replace it with a bare `agy` call. Do not infer success from exit code 0. Stop on REJECT or failed tests; keep independent QA.


For multi-step project work, use versioned plan commands (`harness.py plan create`, `plan next`, `plan run-next`) before delegation. Plans require the user's explicit approval and jobs are scope-gated. The built-in AUTO scheduler reports up to two independent ready tasks but this release serializes actual Antigravity calls. Never bypass this by manually running two agy processes in one workspace.
