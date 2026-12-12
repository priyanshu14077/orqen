import itertools
import json

import pytest

from orqen_core.models import Verdict
from orqen_harness.protocol import Result, ResultStatus, Task
from orqen_workers import sandbox
from orqen_workers.executor import (
    DockerRunner,
    SubprocessRunner,
    make_runner,
    pick_model,
    pick_temperature,
    run_harness,
    sandbox_env,
)

TASK = Task(
    proxy_url="http://127.0.0.1:9",  # nothing listens on the discard port
    run_token="orq_run_x",
    model="claude-haiku-4-5",
    system="x",
    input={"text": "x"},
    max_steps=1,
)


async def test_an_unreachable_proxy_is_an_infrastructure_fault() -> None:
    outcome = await run_harness(TASK, timeout_s=30)
    assert outcome.verdict is Verdict.SYSTEM_ERROR
    assert outcome.infrastructure_fault
    assert outcome.result is not None
    assert outcome.result.status is ResultStatus.PROVIDER_ERROR


async def test_a_run_past_the_time_limit_is_tle() -> None:
    outcome = await run_harness(TASK, timeout_s=0.01)
    assert outcome.verdict is Verdict.TLE
    assert not outcome.infrastructure_fault


def test_the_harness_gets_no_secrets_from_the_executor_env() -> None:
    assert set(sandbox_env()) == {"PATH", "PYTHONUNBUFFERED"}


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


@pytest.mark.parametrize(
    ("done", "verdict"),
    [
        (sandbox.ContainerExit(None, b"", b"", timed_out=True), Verdict.TLE),
        (sandbox.ContainerExit(137, b"", b"Killed", oom_killed=True), Verdict.MLE),
        (sandbox.ContainerExit(125, b"", b"Unable to find image"), Verdict.SYSTEM_ERROR),
        (sandbox.ContainerExit(1, b"", b"Traceback ..."), Verdict.SYSTEM_ERROR),
        (sandbox.ContainerExit(0, b"not json", b""), Verdict.SYSTEM_ERROR),
        (sandbox.ContainerExit(0, OK, b""), None),
    ],
)
async def test_the_docker_runner_maps_container_exits_to_verdicts(
    monkeypatch: pytest.MonkeyPatch, done: sandbox.ContainerExit, verdict: Verdict | None
) -> None:
    seen: dict[str, object] = {}

    async def fake_run(
        cfg: sandbox.SandboxConfig, stdin: bytes, memory_mb: int, timeout_s: float
    ) -> sandbox.ContainerExit:
        seen.update(memory_mb=memory_mb, timeout_s=timeout_s, task=json.loads(stdin))
        return done

    monkeypatch.setattr(sandbox, "run", fake_run)
    outcome = await DockerRunner(CFG)(TASK, 7.0, 192)
    assert outcome.verdict is verdict
    assert seen["memory_mb"] == 192 and seen["timeout_s"] == 7.0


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


def test_the_runtime_setting_picks_the_runner() -> None:
    from orqen_core.settings import Settings

    url = "postgresql+psycopg://x@localhost/x"
    docker = make_runner(Settings(database_url=url, executor_runtime="docker"))
    assert isinstance(docker, DockerRunner)
    sub = make_runner(
        Settings(database_url=url, executor_runtime="subprocess", proxy_url="http://p:1")
    )
    assert isinstance(sub, SubprocessRunner) and sub.proxy_url == "http://p:1"
