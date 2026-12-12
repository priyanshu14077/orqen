"""One locked-down container per test run.

The executor starts the sandbox image with `docker run`, writes the task to its stdin
and reads the result from its stdout, as it would with a subprocess. The flags below
are the whole security boundary, so each one carries its reason; sandbox/README.md
lists what each contains and tests/sandbox/ attacks every one of them.

The container is not started with `--rm`: after it exits the executor asks Docker
whether the kernel killed it for memory, then removes it.
"""

import asyncio
import uuid
from dataclasses import dataclass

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
class ContainerExit:
    returncode: int | None
    stdout: bytes
    stderr: bytes
    timed_out: bool = False
    oom_killed: bool = False


class SandboxUnavailable(Exception):
    """Docker, the image or the network is missing: no run can start."""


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


async def _docker(*args: str, stdin: bytes | None = None) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        "docker",
        *args,
        stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin), DOCKER_TIMEOUT_S)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return -1, b"", b"docker did not answer in time"
    return proc.returncode or 0, out, err


async def preflight(cfg: SandboxConfig) -> None:
    """Fail at startup, not on the first run, when the sandbox can't start."""
    try:
        code, _, err = await _docker("image", "inspect", "--format", "{{.Id}}", cfg.image)
    except FileNotFoundError as exc:
        raise SandboxUnavailable("the docker CLI is not installed") from exc
    if code != 0:
        raise SandboxUnavailable(
            f"sandbox image {cfg.image!r} not found ({err.decode().strip()}); run `make sandbox`"
        )
    code, out, _ = await _docker("network", "inspect", "--format", "{{.Internal}}", cfg.network)
    if code != 0:
        raise SandboxUnavailable(f"network {cfg.network!r} not found; run `make up`")
    if out.strip() != b"true":
        raise SandboxUnavailable(f"network {cfg.network!r} must be internal")


async def run(
    cfg: SandboxConfig,
    stdin: bytes,
    memory_mb: int,
    timeout_s: float,
    command: tuple[str, ...] = (),
) -> ContainerExit:
    """Run the image once with `stdin`. `command` replaces the entrypoint's arguments;
    the attack tests use it, the executor doesn't."""
    name = f"orqen-run-{uuid.uuid4().hex[:16]}"
    proc = await asyncio.create_subprocess_exec(
        "docker",
        "run",
        "--interactive",
        "--name",
        name,
        *docker_flags(cfg, memory_mb),
        *(("--entrypoint", command[0]) if command else ()),
        cfg.image,
        *command[1:],
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        try:
            out, err = await asyncio.wait_for(proc.communicate(stdin), timeout_s + START_GRACE_S)
        except TimeoutError:
            # Killing the CLI would leave the container running: kill the container.
            await _docker("kill", name)
            out, err = await proc.communicate()
            return ContainerExit(proc.returncode, out, err, timed_out=True)
        oom = False
        if proc.returncode != 0:
            code, state, _ = await _docker("inspect", "--format", "{{.State.OOMKilled}}", name)
            oom = code == 0 and state.strip() == b"true"
        return ContainerExit(proc.returncode, out, err, oom_killed=oom)
    finally:
        code, _, err = await _docker("rm", "--force", name)
        if code != 0 and b"No such container" not in err:
            log.warning("sandbox.remove_failed", container=name, error=err.decode()[-200:])
