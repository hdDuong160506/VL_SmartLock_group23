# Worker delivery contract

The launcher generates a prompt beginning with `WORKER TASK`. It provides exact `allowed`, required `expected` paths, specification and selected source context. Worker must use native Edit to modify only those files, refrain from Shell in headless mode, and return exactly one JSON object:

Success: `{"status":"SUCCESS","files":["relative/file.py"]}`
Failure: `{"status":"FAIL","files":[],"reason":"tool denied"}`

Antigravity CLI output is a separate outer JSON envelope (`status`, `response`). Both layers are checked. A SUCCESS string is never proof of file delivery; runner validates log, disk contents and hashes.
