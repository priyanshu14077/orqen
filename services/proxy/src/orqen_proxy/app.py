"""The LLM proxy: the only route from a sandbox to a model.

`POST /v1/messages` accepts the Anthropic Messages format with a run token as the API
key. For each call the proxy:

1. looks up the run token (401 if unknown or expired);
2. refuses models outside the problem's allowlist (400) and spent budgets (402);
3. caps `max_tokens` at what is left of the budget;
4. forwards to the configured provider (500 if the provider fails);
5. adds the tokens to the run's spend and writes an `ops.llm_usage` row with its cost.
"""

import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from orqen_core import runs
from orqen_core.db import DbRole, make_engine, tenant_tx
from orqen_core.logging import configure_logging, get_logger
from orqen_core.models import LlmPurpose
from orqen_core.runs import RunGrant
from orqen_core.settings import get_settings
from orqen_proxy.providers import (
    AnthropicProvider,
    FakeProvider,
    Provider,
    ProviderFailure,
    ProviderRejected,
)
from orqen_proxy.ratelimit import ProviderRateLimiter
from orqen_proxy.wire import MessagesRequest, MessagesUsage, error_body

log = get_logger(__name__)
ANTHROPIC_TIMEOUT_S = 120.0


@dataclass(frozen=True)
class CreditState:
    allowed: bool
    reason: str = ""
    subscription_id: UUID | None = None
    period_start: datetime | None = None
    period_end: datetime | None = None
    credit_usd: float = 0.0


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    settings = get_settings()
    configure_logging("proxy", level=settings.log_level, json=settings.log_json)
    app.state.engine = make_engine(settings.database_url)
    app.state.redis = Redis.from_url(settings.redis_url)
    http_client: httpx.AsyncClient | None = None
    if settings.provider == "fake":
        app.state.provider = FakeProvider(app.state.engine)
        app.state.limiter = ProviderRateLimiter(app.state.redis, "fake", rpm=0)
    elif settings.provider == "anthropic":
        key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else ""
        if not key:
            raise RuntimeError("ORQEN_ANTHROPIC_API_KEY must be set when ORQEN_PROVIDER=anthropic")
        http_client = httpx.AsyncClient(timeout=ANTHROPIC_TIMEOUT_S)
        app.state.provider = AnthropicProvider(
            key, http_client, base_url=settings.anthropic_base_url
        )
        app.state.limiter = ProviderRateLimiter(
            app.state.redis, "anthropic", rpm=settings.provider_rpm
        )
    else:
        raise RuntimeError(f"unknown provider {settings.provider!r}")
    log.info("proxy.started", provider=settings.provider)
    try:
        yield
    finally:
        if http_client is not None:
            await http_client.aclose()
        await app.state.redis.aclose()
        await app.state.engine.dispose()


def refuse(status: int, kind: str, message: str) -> JSONResponse:
    return JSONResponse(error_body(kind, message), status_code=status)


async def check_credit(engine: AsyncEngine, grant: RunGrant) -> CreditState:
    """Verify the user has available credit in the current billing period."""
    async with tenant_tx(engine, grant.tenant_id, DbRole.WORKER) as c:
        row = (
            await c.execute(
                text(
                    """
                    SELECT m.role,
                           s.id AS subscription_id,
                           s.current_period_start,
                           s.current_period_end,
                           p.credit_usd,
                           up.spent_usd
                    FROM identity.memberships m
                    LEFT JOIN billing.subscriptions s
                      ON s.tenant_id = m.tenant_id
                     AND s.user_id = m.user_id
                     AND s.status IN ('trialing', 'active', 'past_due')
                     AND s.current_period_end > now()
                    LEFT JOIN billing.plans p ON p.id = s.plan_id
                    LEFT JOIN billing.usage_periods up
                      ON up.subscription_id = s.id
                     AND up.period_start = s.current_period_start
                    WHERE m.tenant_id = :t AND m.user_id = :u
                    ORDER BY s.created_at DESC NULLS LAST
                    LIMIT 1
                    """
                ),
                {"t": grant.tenant_id, "u": grant.user_id},
            )
        ).first()
        if row is None:
            return CreditState(allowed=False, reason="no active account")
        if row.role in ("admin", "setter"):
            return CreditState(allowed=True)
        if row.subscription_id is None:
            return CreditState(allowed=False, reason="no active subscription")
        credit_usd = float(row.credit_usd)
        if row.spent_usd is None:
            await c.execute(
                text(
                    """
                    INSERT INTO billing.usage_periods
                        (tenant_id, subscription_id, user_id, period_start, period_end,
                         credit_usd)
                    VALUES (:t, :sub, :u, :ps, :pe, :credit)
                    ON CONFLICT (subscription_id, period_start) DO NOTHING
                    """
                ),
                {
                    "t": grant.tenant_id,
                    "sub": row.subscription_id,
                    "u": grant.user_id,
                    "ps": row.current_period_start,
                    "pe": row.current_period_end,
                    "credit": credit_usd,
                },
            )
        elif float(row.spent_usd) >= credit_usd or credit_usd <= 0:
            return CreditState(allowed=False, reason="plan credit limit reached")
        return CreditState(
            allowed=True,
            subscription_id=row.subscription_id,
            period_start=row.current_period_start,
            period_end=row.current_period_end,
            credit_usd=credit_usd,
        )


async def record_usage(
    engine: AsyncEngine,
    grant: RunGrant,
    model: str,
    usage: MessagesUsage,
    latency_ms: int,
    credit: CreditState | None = None,
) -> float:
    """Write one `ops.llm_usage` row and accumulate spend in `billing.usage_periods`."""
    total_tokens = (
        usage.input_tokens
        + usage.output_tokens
        + usage.cache_creation_input_tokens
        + usage.cache_read_input_tokens
    )
    async with tenant_tx(engine, grant.tenant_id, DbRole.WORKER) as c:
        found = await c.execute(
            text(
                """
                INSERT INTO ops.llm_usage (tenant_id, submission_id, test_case_id, user_id,
                    purpose, model, input_tokens, output_tokens, latency_ms, cost_usd)
                SELECT :t, :s, :tc, :u, :purpose, :model, :inp, :out, :lat,
                    coalesce((
                        SELECT (
                            :inp * input_usd_per_mtok
                            + :out * output_usd_per_mtok
                            + :cw * coalesce(cache_write_usd_per_mtok, 0)
                            + :cr * coalesce(cache_read_usd_per_mtok, 0)
                        ) / 1e6
                        FROM billing.model_prices
                        WHERE model = :model AND effective_from <= now()
                        ORDER BY effective_from DESC LIMIT 1
                    ), 0)
                RETURNING cost_usd
                """
            ),
            {
                "t": grant.tenant_id,
                "s": grant.submission_id,
                "tc": grant.test_case_id,
                "u": grant.user_id,
                "purpose": LlmPurpose.AGENT.value,
                "model": model,
                "inp": usage.input_tokens,
                "out": usage.output_tokens,
                "cw": usage.cache_creation_input_tokens,
                "cr": usage.cache_read_input_tokens,
                "lat": latency_ms,
            },
        )
        cost = float(found.scalar_one())
        if credit is not None and credit.subscription_id is not None:
            await c.execute(
                text(
                    """
                    INSERT INTO billing.usage_periods
                        (tenant_id, subscription_id, user_id, period_start, period_end,
                         credit_usd, spent_usd, tokens)
                    VALUES (:t, :sub, :u, :ps, :pe, :credit, :cost, :tokens)
                    ON CONFLICT (subscription_id, period_start) DO UPDATE
                    SET spent_usd = billing.usage_periods.spent_usd + EXCLUDED.spent_usd,
                        tokens = billing.usage_periods.tokens + EXCLUDED.tokens,
                        updated_at = now()
                    """
                ),
                {
                    "t": grant.tenant_id,
                    "sub": credit.subscription_id,
                    "u": grant.user_id,
                    "ps": credit.period_start,
                    "pe": credit.period_end,
                    "credit": credit.credit_usd,
                    "cost": cost,
                    "tokens": total_tokens,
                },
            )
    if cost == 0:
        log.warning("proxy.model_unpriced", model=model)
    return cost


def create_app() -> FastAPI:
    app = FastAPI(title="Orqen LLM proxy", lifespan=lifespan)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/messages")
    async def messages(
        request: Request, x_api_key: Annotated[str | None, Header()] = None
    ) -> JSONResponse:
        redis: Redis = request.app.state.redis
        grant = await runs.load(redis, x_api_key) if x_api_key else None
        if grant is None:
            return refuse(401, "authentication_error", "unknown or expired run token")
        try:
            req = MessagesRequest.model_validate(await request.json())
        except (ValidationError, ValueError) as exc:
            return refuse(400, "invalid_request_error", str(exc)[:500])
        if req.model not in grant.models:
            return refuse(400, "invalid_request_error", f"model {req.model!r} is not allowed")
        if req.temperature is not None and req.temperature > grant.max_temperature:
            return refuse(
                400,
                "invalid_request_error",
                f"temperature {req.temperature:g} is above this problem's cap of "
                f"{grant.max_temperature:g}",
            )
        if grant.remaining_tokens == 0:
            return refuse(402, "budget_exceeded", "the run's token budget is spent")
        credit = await check_credit(request.app.state.engine, grant)
        if not credit.allowed:
            return refuse(402, "budget_exceeded", credit.reason)
        limiter: ProviderRateLimiter = request.app.state.limiter
        if not await limiter.allow():
            return refuse(429, "rate_limit_error", "provider rate limit reached; retry shortly")
        req.max_tokens = min(req.max_tokens, grant.max_output_tokens, grant.remaining_tokens)

        provider: Provider = request.app.state.provider
        started = time.monotonic()
        try:
            resp = await provider.create(req, grant)
        except ProviderRejected as exc:
            return refuse(exc.status_code, "invalid_request_error", str(exc))
        except ProviderFailure as exc:
            log.warning("proxy.provider_failed", error=str(exc))
            return refuse(500, "api_error", str(exc))
        latency_ms = int((time.monotonic() - started) * 1000)

        spent = resp.usage.input_tokens + resp.usage.output_tokens
        await runs.spend(redis, x_api_key or "", spent)
        cost = await record_usage(
            request.app.state.engine, grant, req.model, resp.usage, latency_ms, credit
        )
        log.info(
            "proxy.call",
            submission_id=str(grant.submission_id),
            test_case_id=str(grant.test_case_id),
            model=req.model,
            tokens=spent,
            cost_usd=cost,
            latency_ms=latency_ms,
        )
        return JSONResponse(resp.model_dump())

    return app


app = create_app()
