import asyncio
import itertools
import json
import os
from pathlib import Path

import pytest

from orqen_core.models import Verdict
from orqen_harness.protocol import Result, ResultStatus, Task
from orqen_workers import sandbox
from orqen_workers.executor import (
    make_sandbox,
    outcome_of,
    pick_model,
    pick_temperature,
    run_task,
)

TASK = Task(
    proxy_url="http://127.0.0.1:9",  # nothing listens on the discard port
    run_token="orq_run_x",
    model="claude-haiku-4-5",
    system="x",
    input={"text": "x"},
    max_steps=1,
)


HOST = sandbox.SubprocessSandbox(proxy_url="http://127.0.0.1:9")


async def test_an_unreachable_proxy_is_an_infrastructure_fault() -> None:
    outcome = await run_task(HOST, TASK, timeout_s=30, memory_mb=128)
    assert outcome.verdict is Verdict.SYSTEM_ERROR
    assert outcome.infrastructure_fault
    assert outcome.result is not None
    assert outcome.result.status is ResultStatus.PROVIDER_ERROR


async def test_a_run_past_the_time_limit_is_tle() -> None:
    outcome = await run_task(HOST, TASK, timeout_s=0.01, memory_mb=128)
    assert outcome.verdict is Verdict.TLE
    assert not outcome.infrastructure_fault


def test_a_host_run_gets_no_secrets_from_the_worker_env() -> None:
    assert set(sandbox.bare_env()) == {"PATH", "PYTHONUNBUFFERED"}


async def test_a_host_run_reports_exit_code_stdout_and_duration() -> None:
    done = await HOST.run(
        sandbox.RunSpec(
            stdin=b"hi",
            timeout_s=10,
            memory_mb=64,
            command=("python3", "-c", "import sys; print(sys.stdin.read()); sys.exit(3)"),
        )
    )
    assert (done.exit_code, done.stdout, done.killed, done.fault) == (3, b"hi\n", None, None)
    assert done.duration_ms >= 0


async def test_a_host_run_past_its_timeout_is_killed() -> None:
    done = await HOST.run(
        sandbox.RunSpec(
            stdin=b"", timeout_s=0.5, memory_mb=64, command=("python3", "-c", "while True: pass")
        )
    )
    assert done.killed == "timeout"
    assert done.duration_ms < 5000


def test_a_model_outside_the_allowlist_falls_back_to_the_first() -> None:
    assert pick_model({"model": "gpt-5"}, ["claude-haiku-4-5"]) == "claude-haiku-4-5"
    assert pick_model({"model": "b"}, ["a", "b"]) == "b"


@pytest.mark.parametrize(
    ("payload", "cap", "want"),
    [
        ({}, 1.0, 0.0),
        ({"temperature": 0.4}, 1.0, 0.4),
        ({"temperature": 0.9}, 0.5, 0.5),
        ({"temperature": -1}, 1.0, 0.0),
        ({"temperature": True}, 1.0, 0.0),
        ({"temperature": "hot"}, 1.0, 0.0),
    ],
)
def test_the_temperature_is_the_contestants_choice_clamped_to_the_cap(
    payload: dict[str, object], cap: float, want: float
) -> None:
    assert pick_temperature(payload, cap) == want


CFG = sandbox.SandboxConfig(image="img", network="net", proxy_url="http://relay:8080")
OK = Result(status=ResultStatus.OK, output={"a": 1}).model_dump_json().encode()


def ended(
    exit_code: int | None, out: bytes = b"", err: bytes = b"", **kw: object
) -> sandbox.RunResult:
    return sandbox.RunResult(exit_code, out, err, duration_ms=5, **kw)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("done", "verdict"),
    [
        (ended(None, killed="timeout"), Verdict.TLE),
        (ended(137, err=b"Killed", killed="memory"), Verdict.MLE),
        (
            ended(125, err=b"Unable to find image", fault="sandbox did not start"),
            Verdict.SYSTEM_ERROR,
        ),
        (ended(None, fault="the docker CLI is not installed"), Verdict.SYSTEM_ERROR),
        (ended(1, err=b"Traceback ..."), Verdict.SYSTEM_ERROR),
        (ended(0, b"not json"), Verdict.SYSTEM_ERROR),
        (ended(0, OK), None),
    ],
)
def test_how_a_run_ended_maps_to_a_verdict(
    done: sandbox.RunResult, verdict: Verdict | None
) -> None:
    assert outcome_of(done, 7.0, 192).verdict is verdict


async def test_run_task_sends_the_task_and_limits_through_the_seam() -> None:
    seen: list[sandbox.RunSpec] = []

    class Recorder:
        proxy_url = "http://relay:8080"

        async def run(self, spec: sandbox.RunSpec) -> sandbox.RunResult:
            seen.append(spec)
            return ended(0, OK)

    outcome = await run_task(Recorder(), TASK, 7.0, 192)
    assert outcome.verdict is None and outcome.result is not None
    (spec,) = seen
    assert (spec.timeout_s, spec.memory_mb, spec.command) == (7.0, 192, ())
    assert json.loads(spec.stdin)["run_token"] == TASK.run_token


async def test_the_docker_sandbox_reports_a_container_that_never_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_docker(*args: object, **kwargs: object) -> None:
        raise FileNotFoundError("docker")

    monkeypatch.setattr("asyncio.create_subprocess_exec", no_docker)
    done = await sandbox.DockerSandbox(CFG).run(sandbox.RunSpec(b"", 1.0, 64))
    assert done.fault == "the docker CLI is not installed"


def test_the_sandbox_flags_hold_every_limit() -> None:
    flags = sandbox.docker_flags(CFG, 256)
    pairs = dict(itertools.pairwise(flags))
    assert pairs["--network"] == "net"
    assert pairs["--memory"] == pairs["--memory-swap"] == "256m"
    assert pairs["--pids-limit"] == "64"
    assert pairs["--user"] == "10001:10001"
    assert pairs["--cap-drop"] == "ALL"
    assert pairs["--security-opt"] == "no-new-privileges"
    assert pairs["--pull"] == "never"
    assert "--read-only" in flags
    assert "noexec" in pairs["--tmpfs"]


def test_the_runtime_setting_picks_the_sandbox() -> None:
    from orqen_core.settings import Settings

    url = "postgresql+psycopg://x@localhost/x"
    docker = make_sandbox(Settings(database_url=url, executor_runtime="docker"))
    assert isinstance(docker, sandbox.DockerSandbox)
    sub = make_sandbox(
        Settings(database_url=url, executor_runtime="subprocess", proxy_url="http://p:1")
    )
    assert isinstance(sub, sandbox.SubprocessSandbox) and sub.proxy_url == "http://p:1"


async def test_a_host_run_with_leftover_children_still_stops_at_its_timeout() -> None:
    done = await HOST.run(
        sandbox.RunSpec(
            b"", timeout_s=0.5, memory_mb=64, command=("sh", "-c", "sleep 30 & sleep 30")
        )
    )
    assert done.killed == "timeout"
    assert done.duration_ms < 5000


async def test_a_cancelled_host_run_leaves_nothing_running(tmp_path: Path) -> None:
    pidfile = tmp_path / "pid"
    script = f"sleep 60 & echo $! > {pidfile}; wait"
    run = asyncio.create_task(
        HOST.run(sandbox.RunSpec(b"", timeout_s=30, memory_mb=64, command=("sh", "-c", script)))
    )
    for _ in range(100):
        if pidfile.exists() and pidfile.read_text().strip():
            break
        await asyncio.sleep(0.05)
    child = int(pidfile.read_text())
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run
    for _ in range(40):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return
        await asyncio.sleep(0.05)
    pytest.fail(f"process {child} still running after cancel")


class FakeDockerRun:
    """Stands in for the `docker run` CLI process."""

    def __init__(self, returncode: int, hang: bool = False) -> None:
        self.returncode: int | None = None if hang else returncode
        self.code = returncode
        self.hang = hang
        self.calls = 0

    async def communicate(self, stdin: bytes | None = None) -> tuple[bytes, bytes]:
        self.calls += 1
        if self.hang and self.calls == 1:
            await asyncio.sleep(3600)
        self.returncode = self.code
        return b"", b"docker: Error response from daemon"


def fake_docker(
    monkeypatch: pytest.MonkeyPatch, run: FakeDockerRun, started_at: bytes
) -> list[tuple[str, ...]]:
    calls: list[tuple[str, ...]] = []

    async def spawn(*args: object, **kwargs: object) -> FakeDockerRun:
        return run

    async def docker(*args: str, stdin: bytes | None = None) -> tuple[int, bytes, bytes]:
        calls.append(args)
        if args[:3] == ("inspect", "--format", "{{.State.StartedAt}}"):
            return 0, started_at, b""
        return 0, b"false", b""

    monkeypatch.setattr("asyncio.create_subprocess_exec", spawn)
    monkeypatch.setattr(sandbox, "_docker", docker)
    monkeypatch.setattr(sandbox, "START_GRACE_S", 0.0)
    return calls


@pytest.mark.parametrize(
    ("started_at", "is_fault"),
    [(b"0001-01-01T00:00:00Z\n", True), (b"2026-12-13T10:00:00.1Z\n", False)],
)
async def test_exit_125_is_a_docker_fault_only_when_the_container_never_started(
    monkeypatch: pytest.MonkeyPatch, started_at: bytes, is_fault: bool
) -> None:
    calls = fake_docker(monkeypatch, FakeDockerRun(125), started_at)
    done = await sandbox.DockerSandbox(CFG).run(sandbox.RunSpec(b"", 1.0, 64))
    assert (done.fault is not None) is is_fault
    assert done.exit_code == 125
    assert calls[-1][:2] == ("rm", "--force")


async def test_a_docker_timeout_kills_and_removes_the_container(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = fake_docker(monkeypatch, FakeDockerRun(137, hang=True), b"")
    done = await sandbox.DockerSandbox(CFG).run(sandbox.RunSpec(b"", 0.05, 64))
    assert done.killed == "timeout"
    assert [c[0] for c in calls] == ["kill", "rm"]
    assert calls[0][1] == calls[1][2]  # the same container
