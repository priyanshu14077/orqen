"""Where a test run executes: `SandboxRunner.run(RunSpec) -> RunResult`.

Every run, whatever it executes, goes through this one seam:

    DockerSandbox      one locked-down container per run; the default, and the only
                       runtime for anyone outside the team
    SubprocessSandbox  a host process with a bare environment; for tests and CI,
                       which have no sandbox image. It contains nothing.

A run gets its input on stdin and answers on stdout. `RunResult` reports how it ended
(exit code, output, duration, why it was killed) without judging it; the executor
turns that into a verdict.

DockerSandbox's flags are the whole security boundary, so each one carries its reason;
sandbox/README.md lists what each contains and tests/sandbox/ attacks every one of
them. The container is not started with `--rm`: after it exits the runner asks Docker
whether the kernel killed it for memory, then removes it.
"""

import asyncio
import contextlib
import os
import signal
import sys
import time
import uuid
from dataclasses import dataclass
from typing import Literal, Protocol

from orqen_core.logging import get_logger

log = get_logger(__name__)

# Starting a container takes a moment that the contestant shouldn't pay for.
START_GRACE_S = 3.0
DOCKER_TIMEOUT_S = 15.0


@dataclass(frozen=True)
class SandboxConfig:
    image: str
    network: str
    # The proxy as the container sees it: the relay on the sandbox network.
    proxy_url: str
    cpus: float = 1.0
    pids: int = 64
    tmpfs_mb: int = 16


@dataclass(frozen=True)
class RunSpec:
    stdin: bytes
    timeout_s: float
    memory_mb: int
    # Replaces the image's entrypoint and arguments. Empty runs the harness. The
    # attack tests use it to run hostile code directly.
    command: tuple[str, ...] = ()


KilledReason = Literal["timeout", "memory"]


@dataclass(frozen=True)
class RunResult:
    exit_code: int | None
    # Partial, or empty, when the run was killed.
    stdout: bytes
    stderr: bytes
    # Wall time as the worker saw it, including the runtime's own overhead (starting
    # and inspecting a container); not a measure of the submission's speed.
    duration_ms: int
    killed: KilledReason | None = None
    # The runtime itself failed (Docker missing, the container never started): the
    # run says nothing about the submission.
    fault: str | None = None


class SandboxRunner(Protocol):
    # The proxy as a run sees it; the executor puts it in the task.
    proxy_url: str

    async def run(self, spec: RunSpec) -> RunResult: ...


class SandboxUnavailable(Exception):
    """Docker, the image or the network is missing: no run can start."""


# `docker run` exits 125 when the daemon couldn't start the container at all. Code in
# the container can exit 125 too, so the runner also asks whether it ever started.
DOCKER_RUN_FAILED = 125
# A container that never started reports this start time.
NEVER_STARTED = b"0001-01-01"
# How long to wait for a killed run's pipes to close before giving up on its output.
DRAIN_S = 2.0


def _tail(err: bytes) -> str:
    lines = err.decode(errors="replace").strip().splitlines()
    return lines[-1][:300] if lines else ""


def _elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def docker_flags(cfg: SandboxConfig, memory_mb: int) -> list[str]:
    return [
        # An internal network: no route out. Its only other member is the proxy relay.
        "--network", cfg.network,
        # Nothing in the image can be changed or planted; scratch space is a small
        # tmpfs that can't hold executables.
        "--read-only",
        "--tmpfs", f"/tmp:rw,noexec,nosuid,nodev,size={cfg.tmpfs_mb}m",
        # Memory, with swap equal to it so a run can't spill to disk.
        "--memory", f"{memory_mb}m",
        "--memory-swap", f"{memory_mb}m",
        "--cpus", f"{cfg.cpus:g}",
        # Fork bombs stop at the process limit.
        "--pids-limit", str(cfg.pids),
        "--ulimit", "nofile=256:256",
        "--ulimit", "nproc=256:256",
        # No root, no capabilities, no way to gain either.
        "--user", "10001:10001",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--ipc", "none",
        # Never pull at run time: a missing image is a deploy fault, not a reason to
        # reach a registry mid-run.
        "--pull", "never",
        "--stop-timeout", "1",
    ]  # fmt: skip


async def _drain(proc: asyncio.subprocess.Process) -> tuple[bytes, bytes]:
    """Whatever a killed run had left in its pipes, without waiting on them forever."""
    try:
        return await asyncio.wait_for(proc.communicate(), DRAIN_S)
    except TimeoutError:
        return b"", b""


async def _docker(*args: str, stdin: bytes | None = None) -> tuple[int, bytes, bytes]:
    try:
        proc = await asyncio.create_subprocess_exec(
            "docker",
            *args,
            stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        return 127, b"", b"the docker CLI is not installed"
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin), DOCKER_TIMEOUT_S)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return -1, b"", b"docker did not answer in time"
    return proc.returncode or 0, out, err


async def preflight(cfg: SandboxConfig) -> None:
    """Fail at startup, not on the first run, when the sandbox can't start."""
    code, _, err = await _docker("image", "inspect", "--format", "{{.Id}}", cfg.image)
    if code == 127:
        raise SandboxUnavailable(err.decode())
    if code != 0:
        raise SandboxUnavailable(
            f"sandbox image {cfg.image!r} not found ({err.decode().strip()}); run `make sandbox`"
        )
    code, out, _ = await _docker("network", "inspect", "--format", "{{.Internal}}", cfg.network)
    if code != 0:
        raise SandboxUnavailable(f"network {cfg.network!r} not found; run `make up`")
    if out.strip() != b"true":
        raise SandboxUnavailable(f"network {cfg.network!r} must be internal")


class DockerSandbox:
    def __init__(self, cfg: SandboxConfig) -> None:
        self.cfg = cfg
        self.proxy_url = cfg.proxy_url

    async def run(self, spec: RunSpec) -> RunResult:
        started = time.monotonic()
        cfg, command = self.cfg, spec.command
        # Named before anything starts, so a cancel at any point still removes it.
        name = f"orqen-run-{uuid.uuid4().hex[:16]}"
        try:
            try:
                proc = await asyncio.create_subprocess_exec(
                    "docker",
                    "run",
                    "--interactive",
                    "--name",
                    name,
                    *docker_flags(cfg, spec.memory_mb),
                    *(("--entrypoint", command[0]) if command else ()),
                    cfg.image,
                    *command[1:],
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            except FileNotFoundError:
                return RunResult(
                    None, b"", b"", _elapsed_ms(started), fault="the docker CLI is not installed"
                )
            try:
                out, err = await asyncio.wait_for(
                    proc.communicate(spec.stdin), spec.timeout_s + START_GRACE_S
                )
            except TimeoutError:
                # Killing the CLI would leave the container running: kill the container.
                await _docker("kill", name)
                out, err = await _drain(proc)
                return RunResult(proc.returncode, out, err, _elapsed_ms(started), killed="timeout")
            if proc.returncode == DOCKER_RUN_FAILED and not await _started(name):
                return RunResult(
                    proc.returncode,
                    out,
                    err,
                    _elapsed_ms(started),
                    fault=f"sandbox did not start: {_tail(err)}",
                )
            oom = False
            if proc.returncode != 0:
                code, state, _ = await _docker("inspect", "--format", "{{.State.OOMKilled}}", name)
                oom = code == 0 and state.strip() == b"true"
            return RunResult(
                proc.returncode,
                out,
                err,
                _elapsed_ms(started),
                killed="memory" if oom else None,
            )
        finally:
            code, _, err = await _docker("rm", "--force", name)
            if code != 0 and b"No such container" not in err:
                log.warning("sandbox.remove_failed", container=name, error=err.decode()[-200:])


async def _started(name: str) -> bool:
    """Whether the container ever ran. One that was never created, or never started,
    can't have run the submission's code."""
    code, out, _ = await _docker("inspect", "--format", "{{.State.StartedAt}}", name)
    return code == 0 and not out.strip().startswith(NEVER_STARTED)


def bare_env() -> dict[str, str]:
    """A host run's whole environment. Nothing from the worker's own env leaks in."""
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONUNBUFFERED": "1"}


class SubprocessSandbox:
    """Runs on the host with a bare environment. Enforces the time limit only."""

    def __init__(self, proxy_url: str) -> None:
        self.proxy_url = proxy_url

    async def run(self, spec: RunSpec) -> RunResult:
        started = time.monotonic()
        command = spec.command or (sys.executable, "-m", "orqen_harness")
        proc = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=bare_env(),
            # Its own process group, so a kill reaches every process it started.
            start_new_session=True,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(spec.stdin), spec.timeout_s)
        except TimeoutError:
            _kill_group(proc)
            out, err = await _drain(proc)
            return RunResult(proc.returncode, out, err, _elapsed_ms(started), killed="timeout")
        except BaseException:
            _kill_group(proc)
            raise
        return RunResult(proc.returncode, out, err, _elapsed_ms(started))


def _kill_group(proc: asyncio.subprocess.Process) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(proc.pid, signal.SIGKILL)
