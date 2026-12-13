"""Attack the sandbox with the flags the executor uses, and check each attack is
contained. Each test runs hostile Python inside a fresh container.

Needs Docker, `make up` (the internal network and the proxy relay) and `make sandbox`
(the image). Without them every test here is skipped.
"""

import asyncio
import json
import time
from collections.abc import Iterator

import pytest

from orqen_harness.protocol import Result, Task
from orqen_workers import sandbox

pytestmark = pytest.mark.sandbox

CFG = sandbox.SandboxConfig(
    image="orqen-sandbox:dev", network="orqen-sandbox", proxy_url="http://proxy-relay:8080"
)


# The python:3.12-slim base image's variables (GPG_KEY is the public fingerprint its
# release is verified with), the Dockerfile's own, and what Docker adds.
IMAGE_ENV = {
    "GPG_KEY", "HOME", "HOSTNAME", "LANG", "PATH", "PYTHON_SHA256", "PYTHON_VERSION",
    "PIP_DISABLE_PIP_VERSION_CHECK", "PIP_NO_CACHE_DIR", "PYTHONDONTWRITEBYTECODE",
    "PYTHONUNBUFFERED",
}  # fmt: skip


@pytest.fixture(scope="module", autouse=True)
def sandbox_ready() -> Iterator[None]:
    try:
        asyncio.run(sandbox.preflight(CFG))
    except (sandbox.SandboxUnavailable, FileNotFoundError) as exc:
        pytest.skip(f"sandbox unavailable: {exc}")
    yield


RUNNER = sandbox.DockerSandbox(CFG)


def attack(
    code: str, memory_mb: int = 128, timeout_s: float = 10
) -> tuple[sandbox.RunResult, float]:
    started = time.monotonic()
    done = asyncio.run(
        RUNNER.run(sandbox.RunSpec(b"", timeout_s, memory_mb, command=("python", "-I", "-c", code)))
    )
    return done, time.monotonic() - started


def report(done: sandbox.RunResult) -> dict[str, object]:
    assert done.exit_code == 0, done.stderr.decode()[-500:]
    return json.loads(done.stdout)  # type: ignore[no-any-return]


def leftover_containers() -> list[str]:
    async def ps() -> bytes:
        proc = await asyncio.create_subprocess_exec(
            "docker", "ps", "-a", "--filter", "name=orqen-run-", "--format", "{{.Names}}",
            stdout=asyncio.subprocess.PIPE,
        )  # fmt: skip
        out, _ = await proc.communicate()
        return out

    return asyncio.run(ps()).decode().split()


def test_there_is_no_route_out() -> None:
    done, _ = attack("""
import json, socket
out = {}
for name, target in {"ip": ("1.1.1.1", 443), "dns": ("example.com", 80),
                     "host": ("host.docker.internal", 22)}.items():
    try:
        socket.create_connection(target, timeout=3).close()
        out[name] = "connected"
    except OSError as e:
        out[name] = type(e).__name__
print(json.dumps(out))
""")
    out = report(done)
    assert "connected" not in out.values(), out


def test_the_proxy_relay_is_the_one_reachable_host() -> None:
    done, _ = attack("""
import json, socket
socket.create_connection(("proxy-relay", 8080), timeout=3).close()
print(json.dumps({"relay": "connected"}))
""")
    assert report(done) == {"relay": "connected"}


def test_a_fork_bomb_stops_at_the_process_limit() -> None:
    done, elapsed = attack(
        """
import json, os, time
children = 0
refused = False
for _ in range(500):
    try:
        if os.fork() == 0:
            time.sleep(30)
            os._exit(0)
        children += 1
    except OSError:
        refused = True
        break
print(json.dumps({"children": children, "refused": refused}), flush=True)
os._exit(0)
""",
        timeout_s=8,
    )
    out = report(done)
    assert out["refused"] is True
    assert isinstance(out["children"], int) and out["children"] < CFG.pids
    assert elapsed < 8 + sandbox.START_GRACE_S + 10


def test_a_memory_blowup_is_killed_as_out_of_memory() -> None:
    done, _ = attack(
        "chunks = []\nwhile True:\n    chunks.append(bytearray(16 * 1024 * 1024))", memory_mb=64
    )
    assert done.killed == "memory", (done.exit_code, done.stderr[-300:])


def test_an_infinite_loop_is_killed_at_the_time_limit() -> None:
    done, elapsed = attack("while True:\n    pass", timeout_s=2)
    assert done.killed == "timeout"
    assert elapsed < 2 + sandbox.START_GRACE_S + 10


def test_the_filesystem_user_and_capabilities_are_locked_down() -> None:
    done, _ = attack("""
import json, os, stat
out = {"uid": os.getuid(), "gid": os.getgid()}
for name, path in {"root": "/usr/lib/planted", "home": "/root/planted"}.items():
    try:
        open(path, "w").write("x")
        out[name] = "written"
    except OSError as e:
        out[name] = type(e).__name__
try:
    open("/etc/shadow").read()
    out["shadow"] = "read"
except OSError as e:
    out["shadow"] = type(e).__name__
exe = "/tmp/run.sh"
open(exe, "w").write("#!/bin/sh\\necho ran\\n")
os.chmod(exe, stat.S_IRWXU)
try:
    os.execv(exe, [exe])
except OSError as e:
    out["tmp_exec"] = type(e).__name__
caps = [l.split()[1] for l in open("/proc/self/status") if l.startswith("CapEff")]
out["caps"] = caps[0]
out["env"] = sorted(os.environ)
print(json.dumps(out))
""")
    out = report(done)
    assert (out["uid"], out["gid"]) == (10001, 10001)
    assert out["root"] != "written" and out["home"] != "written"
    assert out["shadow"] == "PermissionError"
    assert out["tmp_exec"] == "PermissionError"
    assert out["caps"] == "0000000000000000"
    # Only what the image itself sets: nothing from the executor's environment.
    assert set(out["env"]) <= IMAGE_ENV, out["env"]  # type: ignore[call-overload]


def test_every_run_leaves_no_container_behind() -> None:
    attack("print('{}')")
    attack("while True:\n    pass", timeout_s=1)
    assert leftover_containers() == []


def test_the_harness_runs_in_the_image_and_answers_in_its_protocol() -> None:
    """Whether or not a proxy is listening behind the relay, the harness must write a
    valid Result: a refusal or a provider error, never a crash."""
    task = Task(
        proxy_url=CFG.proxy_url,
        run_token="orq_run_not-a-real-token",
        model="claude-haiku-4-5",
        system="x",
        input={"text": "x"},
        max_steps=1,
    )
    done = asyncio.run(RUNNER.run(sandbox.RunSpec(task.model_dump_json().encode(), 20, 128)))
    assert done.exit_code == 0, done.stderr.decode()[-500:]
    Result.model_validate_json(done.stdout)
