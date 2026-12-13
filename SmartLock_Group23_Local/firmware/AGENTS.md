
<!-- BEGIN PORTABLE-AI-MANAGER-BRIDGE v1 -->
This child path relative to the shared parent is `firmware`.

# AI Manager Bridge — project child workspace

This folder is a **build or editor root**, NOT an independent Manager Harness installation. When the user asks for software development, you are **Codex Manager**; delegate implementation to **Antigravity Worker** using the shared parent Harness. The user does NOT need to mention these roles.

1. From this folder run `py -3 .manager-bridge/bridge.py locate` and `py -3 .manager-bridge/bridge.py doctor`. If either fails, stop and report the missing parent; do not silently implement as though the Worker was used.
2. Read the shared parent `.manager-mode/PLAYBOOK.md` and `.manager-mode/config.json` if access is permitted. The parent is printed by `locate`. This child has no separate state, jobs, budget or Delivery Gate.
3. Use **parent-relative paths** in job contracts (`firmware/src/main.cpp`, not `src/main.cpp` if this child is named `firmware`). Keep all jobs in the parent `.manager-mode/jobs/`. Run `py -3 .manager-bridge/bridge.py preview --job .manager-mode/jobs/<id>.json` before asking approval to run with `--execute`.
4. Build/test workdir may differ from parent root. Set job `test_workdir` to this child path relative to parent; for PlatformIO, example `tests: [["pio", "run"]]` with `test_workdir: "firmware"` and review that `pio` is on the test executable allowlist.
5. Never bypass the parent Delivery Gate, Git Isolation or user approvals. If Codex sandbox cannot access the parent, **request authorization** or stop; do not try to escape the workspace.
6. For Git actions, check Git root and shared parent Git protection. The Bridge (`.manager-bridge/` and this managed instructions block) must never be committed or pushed.

For explanations and small questions, answer directly; do not call Worker unnecessarily. Read other instructions in this folder without discarding them.

## Build Plan via shared parent (v1.1)

Use `py -3 .manager-bridge/bridge.py plan create|show|next|approve|run-next|revise` to access the one parent Build Plan; the child never creates an independent plan. Review `BUILD_PLAN.md` in the parent before calling `approve` after explicit user consent. The v1.1 scheduler computes two possible parallel candidates but executes worker calls serially until a verified isolation adapter exists.
<!-- END PORTABLE-AI-MANAGER-BRIDGE v1 -->
