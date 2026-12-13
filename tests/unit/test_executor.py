import itertools
import json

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
