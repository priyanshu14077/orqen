# sandbox

The image every test run executes in: `python:3.12-slim` plus `orqen_harness` and its
pinned dependencies, nothing else.

```
make sandbox     # build orqen-sandbox:dev
```

The executor starts one container per test with the flags in
`services/workers/src/orqen_workers/sandbox.py`:

| Limit | Flag | Contains |
|---|---|---|
| Network | `--network orqen-sandbox` (internal) | No route out; the only reachable host is `proxy-relay`, which forwards to the LLM proxy |
| Memory | `--memory` = `--memory-swap` = the problem's `mem_limit_mb` | Memory blow-ups: the kernel kills the container, the verdict is `MLE` |
| Processes | `--pids-limit 64` | Fork bombs |
| CPU | `--cpus 1` | One run starving the host |
| Time | the executor kills the container at the problem's `time_limit_ms` | Infinite loops: `TLE` |
| Filesystem | `--read-only`, a 16 MB `noexec` tmpfs at `/tmp` | Writing to or planting files in the image |
| Privileges | `--user 10001`, `--cap-drop ALL`, `no-new-privileges` | Escalation inside the container |

The container's only credential is its run token. `tests/sandbox/` attacks each limit;
run it with `make test-sandbox` after `make sandbox`.

Set `ORQEN_EXECUTOR_RUNTIME=subprocess` to run the harness as a plain host process
instead. Tests and CI do this; never do it where people outside the team can submit.
