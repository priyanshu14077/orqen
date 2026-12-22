"""The v1 API: account provisioning and submissions.

Every route needs a Supabase access token. Queries run in `tenant_tx` as the caller's
database role, so row-level security decides what a caller may read and write; the
gateway adds no checks of its own beyond mapping database refusals to HTTP.

    GET  /v1/me                  the caller's account
    POST /v1/me                  create the Orqen account on first sign-in
    POST /v1/submissions         queue a submission (202)

Reads live in `reads.py`, the live event stream in `live.py`.
"""

import ast
import json
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from orqen_core import keys, streams
from orqen_core.db import DbRole, tenant_tx
from orqen_core.logging import get_logger
from orqen_core.models import Mode, Role, SubmissionKind, SubmissionMsg, SubmissionStatus
from orqen_gateway.deps import NO_ACCOUNT, AsMember, Caller, Member, Tenant, refusal

log = get_logger(__name__)
router = APIRouter(prefix="/v1")

# ---------------------------------------------------------------------------- /v1/me


class MeOut(BaseModel):
    user_id: UUID
    handle: str
    role: Role
    plan_id: str | None
    subscription_status: str | None


@router.post("/me")
async def me(request: Request, caller: Caller, tenant_id: Tenant) -> MeOut:
    """Create the caller's user row, contestant membership and free trial if missing.

    Safe to call on every sign-in: each insert skips rows that exist, and the
    one-trial-per-user index stops a second trial.
    """
    if caller.email is None:
        raise HTTPException(400, "the token carries no email")
    async with tenant_tx(request.app.state.engine, tenant_id, DbRole.WORKER) as c:
        params = {"t": tenant_id, "u": caller.user_id, "email": caller.email}
        await c.execute(
            text(
                "INSERT INTO identity.users (id, email) VALUES (:u, :email)"
                " ON CONFLICT (id) DO NOTHING"
            ),
            params,
        )
        await c.execute(
            text(
                "INSERT INTO identity.memberships (tenant_id, user_id, role)"
                " VALUES (:t, :u, 'contestant') ON CONFLICT DO NOTHING"
            ),
            params,
        )
        await c.execute(
            text(
                """
                INSERT INTO billing.subscriptions (tenant_id, user_id, plan_id, status,
                    current_period_start, current_period_end)
                SELECT :t, :u, id, 'trialing', now(), now() + make_interval(days => period_days)
                FROM billing.plans WHERE is_trial AND active
                ORDER BY id LIMIT 1
                ON CONFLICT DO NOTHING
                """
            ),
            params,
        )
        found = await read_me(c, tenant_id, caller.user_id)
    assert found is not None
    return found


ME_SQL = """
    SELECT u.handle, m.role, s.plan_id, s.status
    FROM identity.users u
    JOIN identity.memberships m ON m.user_id = u.id AND m.tenant_id = :t
    LEFT JOIN LATERAL (
        SELECT plan_id, status FROM billing.subscriptions
        WHERE tenant_id = :t AND user_id = u.id
        ORDER BY created_at DESC LIMIT 1
    ) s ON true
    WHERE u.id = :u
"""


async def read_me(c: AsyncConnection, tenant_id: UUID, user_id: UUID) -> MeOut | None:
    row = (await c.execute(text(ME_SQL), {"t": tenant_id, "u": user_id})).first()
    if row is None:
        return None
    return MeOut(
        user_id=user_id,
        handle=row.handle,
        role=Role(row.role),
        plan_id=row.plan_id,
        subscription_status=row.status,
    )


@router.get("/me")
async def get_me(request: Request, caller: Caller, tenant_id: Tenant) -> MeOut:
    """The caller's account, or 403 if `POST /v1/me` hasn't created it yet."""
    async with tenant_tx(request.app.state.engine, tenant_id, DbRole.WORKER) as c:
        found = await read_me(c, tenant_id, caller.user_id)
    if found is None:
        raise HTTPException(403, NO_ACCOUNT)
    return found


# ------------------------------------------------------------------- /v1/submissions


def _validate_agent_code(source: str) -> None:
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise ValueError(f"syntax error on line {exc.lineno}: {exc.msg}") from exc
    solves = [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "solve"
    ]
    if not solves:
        raise ValueError("code must define a top-level solve(task, llm, tools) function")
    fn = solves[-1]
    pos_count = len(fn.args.posonlyargs) + len(fn.args.args)
    if not fn.args.vararg and not (1 <= pos_count <= 3):
        raise ValueError("solve() must accept 1 to 3 positional arguments")
    required_kwonly = [
        kw
        for kw, default in zip(fn.args.kwonlyargs, fn.args.kw_defaults, strict=True)
        if default is None
    ]
    if required_kwonly:
        raise ValueError("solve() cannot require keyword-only arguments")


class SubmissionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    problem_id: UUID
    mode: Mode = Mode.SUBMIT
    kind: SubmissionKind = SubmissionKind.PROMPT
    prompt: str | None = Field(default=None, min_length=1, max_length=20_000)
    code: str | None = Field(default=None, min_length=1, max_length=65_536)
    model: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=1)
    contest_id: UUID | None = None

    @model_validator(mode="after")
    def _check_payload_matches_kind(self) -> "SubmissionIn":
        if self.kind is SubmissionKind.PROMPT:
            if self.code is not None:
                raise ValueError("code must not be provided when kind='prompt'")
            if not self.prompt or not self.prompt.strip():
                raise ValueError("prompt is required when kind='prompt'")
        else:
            if self.prompt is not None:
                raise ValueError("prompt must not be provided when kind='code'")
            if not self.code or not self.code.strip():
                raise ValueError("code is required when kind='code'")
            _validate_agent_code(self.code)
        return self


class SubmissionAccepted(BaseModel):
    submission_id: UUID
    status: SubmissionStatus


@router.post("/submissions", status_code=202)
async def create_submission(
    request: Request,
    response: Response,
    body: SubmissionIn,
    who: AsMember,
    idempotency_key: Annotated[str | None, Header(max_length=128)] = None,
) -> SubmissionAccepted:
    engine: AsyncEngine = request.app.state.engine
    tenant_id, user_id = who.tenant_id, who.user_id
    trace_id: str = request.state.trace_id
    payload: dict[str, Any] = (
        {"code": body.code} if body.kind is SubmissionKind.CODE else {"prompt": body.prompt}
    )
    if body.model:
        payload["model"] = body.model
    if body.temperature is not None:
        payload["temperature"] = body.temperature
    try:
        async with who.tx(engine) as c:
            problem = (
                await c.execute(
                    text(
                        "SELECT models_allowed, max_temperature, kinds FROM authoring.problems"
                        " WHERE id = :p"
                    ),
                    {"p": body.problem_id},
                )
            ).first()
            if problem is None:
                raise HTTPException(404, "problem not found")
            if body.kind.value not in problem.kinds:
                raise HTTPException(
                    422,
                    f"kind {body.kind.value!r} is not allowed on this problem; "
                    f"pick one of {problem.kinds}",
                )
            if body.model and body.model not in problem.models_allowed:
                raise HTTPException(
                    422,
                    f"model {body.model!r} is not allowed; pick one of {problem.models_allowed}",
                )
            if body.temperature is not None and body.temperature > problem.max_temperature:
                raise HTTPException(
                    422, f"temperature is capped at {float(problem.max_temperature):g}"
                )
            found = await c.execute(
                text(
                    """
                    INSERT INTO judging.submissions (tenant_id, user_id, problem_id,
                        contest_id, kind, mode, payload, idempotency_key, trace_id)
                    VALUES (:t, :u, :p, :c, :kind, :mode, CAST(:payload AS jsonb), :idem,
                        :trace)
                    RETURNING id
                    """
                ),
                {
                    "t": tenant_id,
                    "u": user_id,
                    "p": body.problem_id,
                    "c": body.contest_id,
                    "kind": body.kind.value,
                    "mode": body.mode.value,
                    "payload": json.dumps(payload, ensure_ascii=False),
                    "idem": idempotency_key,
                    "trace": trace_id,
                },
            )
            submission_id: UUID = found.scalar_one()
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == "23505" and idempotency_key:
            response.status_code = 200
            return await _replay(engine, who, idempotency_key)
        if mapped := refusal(exc):
            raise mapped from exc
        raise

    msg = SubmissionMsg(
        tenant_id=tenant_id,
        trace_id=trace_id,
        submission_id=submission_id,
        user_id=user_id,
        problem_id=body.problem_id,
        mode=body.mode,
    )
    lane = streams.SUBMISSIONS_PRIORITY if body.mode is Mode.RUN else streams.SUBMISSIONS
    redis: Redis = request.app.state.redis
    await redis.xadd(lane.name, msg.to_fields())  # type: ignore[arg-type]
    await redis.hset(
        keys.sub_status(tenant_id, submission_id),
        mapping={"status": SubmissionStatus.QUEUED.value, "seq": 0},
    )
    await redis.expire(keys.sub_status(tenant_id, submission_id), keys.TTL_SUBMISSION_STATE_S)
    response.headers["Location"] = f"/v1/submissions/{submission_id}"
    log.info("submission.queued", submission_id=str(submission_id), mode=body.mode.value)
    return SubmissionAccepted(submission_id=submission_id, status=SubmissionStatus.QUEUED)


async def _replay(engine: AsyncEngine, who: Member, key: str) -> SubmissionAccepted:
    async with who.tx(engine) as c:
        row = (
            await c.execute(
                text(
                    "SELECT id, status FROM judging.submissions"
                    " WHERE tenant_id = :t AND user_id = :u AND idempotency_key = :k"
                ),
                {"t": who.tenant_id, "u": who.user_id, "k": key},
            )
        ).one()
    return SubmissionAccepted(submission_id=row.id, status=SubmissionStatus(row.status))
