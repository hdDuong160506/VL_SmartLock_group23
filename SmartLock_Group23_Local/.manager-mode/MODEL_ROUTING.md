# Model routing (v1.0)

The current adapter is Antigravity CLI. `config.json` contains `worker_argv` and optional `model`; null uses the locally configured CLI default. Codex may inspect `agy models` on the user's own machine to choose a model that exists and is authorized. Do not assume Gemini 4 Hydrogen is universally available. Additional providers require new adapters and tests; they are not implemented in this release.

Codex chooses whether to delegate based on cost, testability, project scope and permissions. It may handle brief advice directly. `max_calls_per_task` and `max_calls_per_project` prevent exceeding configured budgets through this runner, but do not globally control independent CLI usage.
