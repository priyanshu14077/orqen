# The sandbox: one container per test run, holding only the harness.
#
# Build from the repository root (`make sandbox`), which first writes the harness's
# pinned dependencies from uv.lock to sandbox/requirements.txt.
#
# The executor runs it read-only, as an unprivileged user with every capability
# dropped, on the internal orqen-sandbox network whose only reachable host is the
# proxy relay. See services/workers/src/orqen_workers/sandbox.py for the flags.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

COPY sandbox/requirements.txt /tmp/requirements.txt
COPY packages/harness /tmp/harness
RUN pip install --no-deps -r /tmp/requirements.txt \
 && pip install --no-deps /tmp/harness \
 && rm -rf /tmp/requirements.txt /tmp/harness \
 && useradd --uid 10001 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin sandbox

USER 10001:10001
WORKDIR /tmp
# -I: isolated mode, so neither the environment nor the working directory can change
# what Python imports.
ENTRYPOINT ["python", "-I", "-m", "orqen_harness"]
