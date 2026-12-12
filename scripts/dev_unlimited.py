"""Put every account in the local dev database on the `pro` plan, active for ten years.

For using Orqen yourself while building it: no trial cap, no expired trial. The plan
limits stay enforced; this only gives local accounts a plan that allows more. It
refuses any database that isn't on this machine, so it can't touch a shared or
production one. Accounts created later get the normal trial; run it again.

    make dev-unlimited
"""

import asyncio
import sys
from urllib.parse import urlsplit

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from orqen_core.settings import Settings

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
PLAN = "pro"
YEARS = 10

UPGRADE = text(
    """
    WITH live AS (
        UPDATE billing.subscriptions s
        SET plan_id = :plan, status = 'active', current_period_start = now(),
            current_period_end = now() + make_interval(years => :years), updated_at = now()
        WHERE s.status IN ('trialing', 'active', 'past_due')
        RETURNING s.tenant_id, s.user_id
    ),
    added AS (
        INSERT INTO billing.subscriptions
            (tenant_id, user_id, plan_id, status, current_period_start, current_period_end)
        SELECT m.tenant_id, m.user_id, :plan, 'active',
               now(), now() + make_interval(years => :years)
        FROM identity.memberships m
        WHERE NOT EXISTS (
            SELECT FROM live WHERE live.tenant_id = m.tenant_id AND live.user_id = m.user_id
        )
        RETURNING tenant_id, user_id
    )
    SELECT u.handle FROM (SELECT * FROM live UNION ALL SELECT * FROM added) x
    JOIN identity.users u ON u.id = x.user_id
    ORDER BY u.handle
    """
)


async def main() -> int:
    url = Settings().database_url
    host = urlsplit(url).hostname or ""
    if host not in LOCAL_HOSTS:
        print(f"refusing: ORQEN_DATABASE_URL points at {host!r}, not this machine", file=sys.stderr)
        return 1
    engine = create_async_engine(url)
    try:
        async with engine.begin() as c:
            handles = (await c.execute(UPGRADE, {"plan": PLAN, "years": YEARS})).scalars().all()
    finally:
        await engine.dispose()
    print(f"{len(handles)} local accounts on '{PLAN}' for {YEARS} years: {', '.join(handles)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
