"""Seed a development database: the single `orqen` tenant, the platform owner as its
admin and the author of every problem in `scripts.catalog` (each with sample and
hidden tests and an active eval rule), two contestants on a free trial, and one
published demo contest.

Users come from an `AuthProvider`. Against Supabase, `SupabaseAuth` creates them in
Supabase Auth through the admin API, and their Auth ids become `users.id`. Against
plain Postgres, such as CI, `StaticIds` derives the ids from the email instead.

Idempotent: every insert is ON CONFLICT DO NOTHING and Supabase users are looked up
before they are created, so running it twice changes nothing.

    uv run python -m scripts.seed
"""

import asyncio
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from orqen_core.db import make_engine
from orqen_core.models import Role
from orqen_core.settings import get_settings
from scripts.catalog import CATALOG, MODEL, ProblemSpec
from scripts.catalog.extraction import INVOICE_EXTRACTOR

SEED_PASSWORD = os.environ.get("ORQEN_SEED_PASSWORD", "orqen-dev-password")
TENANT = "orqen"
OWNER = "owner@orqen.test"
CONTESTANTS = ("alice@orqen.test", "bob@orqen.test")

# The demo contest. While it runs, its problems take contest submits only, so the
# starter problem stays out of it: the practice flow and its tests keep working.
CONTEST_SLUG = "weekly-1"
CONTEST_PROBLEMS = ("contact-card", "ticket-triage", "date-normalizer", "order-total")


def sid(*parts: str) -> UUID:
    """A stable id for a seed row, so tests and docs can refer to it."""
    return uuid5(NAMESPACE_URL, "orqen-seed:" + ":".join(parts))


# The starter problem every seeded tenant gets; tests refer to it by these names.
STARTER = INVOICE_EXTRACTOR
PROBLEM_SLUG = STARTER.slug
STATEMENT = STARTER.statement
TESTS: list[tuple[dict[str, Any], dict[str, Any], bool]] = [
    (c.input, c.expected, c.sample) for c in STARTER.cases
]
EVAL_RULE_V1: dict[str, Any] = STARTER.rule


class AuthProvider(Protocol):
    async def ensure_user(self, email: str) -> UUID:
        """Return the auth user id for `email`, creating the user if needed."""
        ...


class StaticIds:
    """Plain Postgres has no auth service: derive a stable id from the email."""

    async def ensure_user(self, email: str) -> UUID:
        return sid("user", email)


class SupabaseAuth:
    """Creates users through the Supabase Auth admin API with the secret key."""

    def __init__(self, url: str, secret_key: str, password: str) -> None:
        headers = {"apikey": secret_key}
        if secret_key.startswith("eyJ"):  # a legacy service_role JWT also needs Bearer
            headers["Authorization"] = f"Bearer {secret_key}"
        self._client = httpx.AsyncClient(
            base_url=f"{url.rstrip('/')}/auth/v1/admin", headers=headers, timeout=15
        )
        self._password = password
        self._existing: dict[str, UUID] | None = None

    async def ensure_user(self, email: str) -> UUID:
        if self._existing is None:
            resp = await self._client.get("/users", params={"page": 1, "per_page": 1000})
            resp.raise_for_status()
            self._existing = {u["email"]: UUID(u["id"]) for u in resp.json()["users"]}
        if email not in self._existing:
            resp = await self._client.post(
                "/users",
                json={"email": email, "password": self._password, "email_confirm": True},
            )
            resp.raise_for_status()
            self._existing[email] = UUID(resp.json()["id"])
        return self._existing[email]

    async def aclose(self) -> None:
        await self._client.aclose()


async def insert(conn: AsyncConnection, table: str, row: dict[str, Any]) -> None:
    cols = ", ".join(row)
    params = ", ".join(f":{c}" for c in row)
    await conn.execute(
        text(f"INSERT INTO {table} ({cols}) VALUES ({params}) ON CONFLICT DO NOTHING"), row
    )


# USD per million tokens, from Anthropic's price list. The proxy prices each call
# from the latest row for its model.
MODEL_PRICES = [
    (MODEL, datetime(2025, 10, 15, tzinfo=UTC), 1.00, 5.00, 0.10, 1.25),
    ("claude-sonnet-4-5", datetime(2025, 10, 15, tzinfo=UTC), 3.00, 15.00, 0.30, 3.75),
    ("claude-opus-4-5", datetime(2025, 10, 15, tzinfo=UTC), 5.00, 25.00, 0.50, 6.25),
]


async def seed(conn: AsyncConnection, auth: AuthProvider) -> None:
    """The platform: model prices, the `orqen` tenant, its owner, two contestants and
    the problem catalog."""
    for model, effective_from, input_price, output_price, cache_read, cache_write in MODEL_PRICES:
        await insert(
            conn,
            "billing.model_prices",
            {
                "model": model,
                "effective_from": effective_from,
                "input_usd_per_mtok": input_price,
                "output_usd_per_mtok": output_price,
                "cache_read_usd_per_mtok": cache_read,
                "cache_write_usd_per_mtok": cache_write,
            },
        )
    tenant_id = await seed_tenant(
        conn, auth, TENANT, "Orqen", OWNER, CONTESTANTS, platform_owner=True, problems=CATALOG
    )
    await add_contest(conn, tenant_id, TENANT, CONTEST_SLUG, CONTEST_PROBLEMS)


async def add_contest(
    conn: AsyncConnection,
    tenant_id: UUID,
    tenant_slug: str,
    slug: str,
    problem_slugs: tuple[str, ...],
) -> UUID:
    """A published contest holding `problem_slugs` as A, B, C... It starts an hour before
    the first seed and runs for a week. A later seed keeps it as it is, so its standings
    survive reseeding; once it ends, its problems return to the practice archive."""
    if STARTER.slug in problem_slugs:
        raise ValueError("the starter problem must stay in the practice archive")
    contest_id = sid("contest", tenant_slug, slug)
    now = datetime.now(UTC)
    await insert(
        conn,
        "competition.contests",
        {
            "id": contest_id,
            "tenant_id": tenant_id,
            "slug": slug,
            "title": "Weekly #1",
            "description_md": "Four problems from the catalog. Ranked ICPC-style: most "
            "accepted first, then the lowest penalty.",
            "starts_at": now - timedelta(hours=1),
            "ends_at": now + timedelta(days=7),
            "penalty_minutes": 20,
            "visibility": "published",
        },
    )
    for ordinal, problem_slug in enumerate(problem_slugs, start=1):
        await insert(
            conn,
            "competition.contest_problems",
            {
                "tenant_id": tenant_id,
                "contest_id": contest_id,
                "problem_id": sid("problem", tenant_slug, problem_slug),
                "label": chr(ord("A") + ordinal - 1),
                "ordinal": ordinal,
            },
        )
    return contest_id


async def seed_tenant(
    conn: AsyncConnection,
    auth: AuthProvider,
    slug: str,
    name: str,
    admin_email: str,
    contestant_emails: tuple[str, ...],
    *,
    platform_owner: bool = False,
    problems: list[ProblemSpec] | None = None,
) -> UUID:
    """A tenant with one admin who authors `problems` (the starter problem by default),
    and contestants on a free trial. Tests call this for a second tenant to check
    isolation.

    A trial starts when it is first seeded. A later run keeps a running trial as it is
    and starts a fresh one when it has ended, so reseeding revives the dev accounts.
    """
    trial_start = datetime.now(UTC)
    tenant_id = sid("tenant", slug)
    await insert(conn, "identity.tenants", {"id": tenant_id, "slug": slug, "name": name})

    admin_id = await add_member(conn, auth, tenant_id, admin_email, Role.ADMIN, platform_owner)
    for email in contestant_emails:
        user_id = await add_member(conn, auth, tenant_id, email, Role.CONTESTANT)
        await renew_trial(conn, sid("subscription", slug, email), tenant_id, user_id, trial_start)

    for spec in problems or [STARTER]:
        await add_problem(conn, tenant_id, slug, admin_id, spec)
    return tenant_id


async def renew_trial(
    conn: AsyncConnection, sub_id: UUID, tenant_id: UUID, user_id: UUID, start: datetime
) -> None:
    """The seeded contestant's own subscription row: created, or restarted once it ended."""
    await conn.execute(
        text(
            """
            INSERT INTO billing.subscriptions (id, tenant_id, user_id, plan_id, status,
                current_period_start, current_period_end)
            VALUES (:id, :t, :u, 'free_trial', 'trialing', :start, :end)
            ON CONFLICT (id) DO UPDATE
                SET status = 'trialing',
                    current_period_start = EXCLUDED.current_period_start,
                    current_period_end = EXCLUDED.current_period_end,
                    updated_at = now()
                WHERE billing.subscriptions.current_period_end <= now()
            """
        ),
        {
            "id": sub_id,
            "t": tenant_id,
            "u": user_id,
            "start": start,
            "end": start + timedelta(days=7),
        },
    )


async def add_problem(
    conn: AsyncConnection, tenant_id: UUID, tenant_slug: str, admin_id: UUID, spec: ProblemSpec
) -> None:
    """One published problem with its active eval rule (version 1) and test cases."""
    problem_id = sid("problem", tenant_slug, spec.slug)
    limits = spec.effective_limits
    await insert(
        conn,
        "authoring.problems",
        {
            "id": problem_id,
            "tenant_id": tenant_id,
            "slug": spec.slug,
            "title": spec.title,
            "statement_md": spec.statement,
            "category": spec.category,
            "difficulty": spec.difficulty,
            "skills": list(spec.skills),
            "kinds": list(spec.kinds),
            "tools_spec": json.dumps(spec.tools_spec),
            "models_allowed": list(spec.models),
            "time_limit_ms": limits.time_limit_ms,
            "mem_limit_mb": limits.mem_limit_mb,
            "token_budget_per_test": limits.token_budget_per_test,
            "max_steps": limits.max_steps,
            "visibility": "published",
            "created_by": admin_id,
        },
    )
    await insert(
        conn,
        "authoring.eval_rules",
        {
            "id": sid("eval_rule", tenant_slug, spec.slug, "1"),
            "tenant_id": tenant_id,
            "problem_id": problem_id,
            "version": 1,
            "spec": json.dumps(spec.rule),
            "status": "active",
            "created_by": admin_id,
        },
    )
    for ordinal, case in enumerate(spec.cases, start=1):
        await insert(
            conn,
            "authoring.test_cases",
            {
                "id": sid("test_case", tenant_slug, spec.slug, str(ordinal)),
                "tenant_id": tenant_id,
                "problem_id": problem_id,
                "ordinal": ordinal,
                "input": json.dumps(case.input),
                "expected": json.dumps(case.expected),
                "is_sample": case.sample,
            },
        )


async def add_member(
    conn: AsyncConnection,
    auth: AuthProvider,
    tenant_id: UUID,
    email: str,
    role: Role,
    platform_owner: bool = False,
) -> UUID:
    user_id = await auth.ensure_user(email)
    await insert(
        conn,
        "identity.users",
        {"id": user_id, "email": email, "is_platform_owner": platform_owner},
    )
    await insert(
        conn,
        "identity.memberships",
        {"tenant_id": tenant_id, "user_id": user_id, "role": role.value},
    )
    return user_id


async def has_auth_schema(conn: AsyncConnection) -> bool:
    found = await conn.execute(
        text("SELECT 1 FROM information_schema.tables WHERE table_schema = 'auth'")
    )
    return found.first() is not None


async def main() -> None:
    settings = get_settings()
    key = settings.supabase_secret_key
    if key and key.get_secret_value().startswith("sb_publishable_"):
        sys.exit(
            "ORQEN_SUPABASE_SECRET_KEY holds a publishable key. The Auth admin API needs a "
            "secret key (sb_secret_...) from Settings > API Keys."
        )
    engine = make_engine(settings.database_url, pool_size=1)
    auth: AuthProvider
    supabase: SupabaseAuth | None = None
    try:
        async with engine.begin() as conn:
            if settings.supabase_url and settings.supabase_secret_key:
                supabase = SupabaseAuth(
                    settings.supabase_url,
                    settings.supabase_secret_key.get_secret_value(),
                    SEED_PASSWORD,
                )
                auth = supabase
            elif await has_auth_schema(conn):
                sys.exit(
                    "This database has Supabase's auth schema. Set ORQEN_SUPABASE_URL and "
                    "ORQEN_SUPABASE_SECRET_KEY so the seed can create users in Supabase Auth."
                )
            else:
                auth = StaticIds()
            await seed(conn, auth)
    finally:
        if supabase is not None:
            await supabase.aclose()
        await engine.dispose()
    logins = ", ".join((OWNER, *CONTESTANTS))
    where = f"Supabase Auth, password {SEED_PASSWORD!r}" if supabase else "no auth service"
    print(f"Seeded tenant {TENANT!r}. Users: {logins} ({where})", file=sys.stderr)


if __name__ == "__main__":
    asyncio.run(main())
