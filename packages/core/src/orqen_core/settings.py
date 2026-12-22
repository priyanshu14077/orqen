from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="ORQEN_", extra="ignore")

    env: str = "dev"
    log_level: str = "INFO"
    log_json: bool = True

    # Supabase Postgres through the Supavisor session pooler (IPv4, port 5432).
    database_url: str
    # Migrations need a single real Postgres session, so Supabase recommends the
    # direct connection. Falls back to database_url when unset.
    migration_database_url: str | None = None
    redis_url: str = "redis://localhost:6380/0"

    # Supabase Auth owns users and passwords. The secret key (sb_secret_...) is for
    # server-side admin calls only and must never reach a browser or a sandbox.
    supabase_url: str | None = None
    supabase_secret_key: SecretStr | None = None

    # Only the proxy reads this. Nothing that runs in the sandbox may ever see it.
    anthropic_api_key: SecretStr | None = None
    anthropic_base_url: str = "https://api.anthropic.com"
    # Which backend the proxy forwards to. `fake` answers every test with its
    # expected output, so the whole pipeline runs without a provider key.
    provider: Literal["fake", "anthropic"] = "fake"
    # Requests per minute allowed to external providers across all executors (0 disables).
    provider_rpm: int = 50
    # Where the harness reaches the proxy when it runs as a host process.
    proxy_url: str = "http://localhost:8080"

    # Where the executor runs the harness: `docker`, one sandbox container per test, or
    # `subprocess`, a bare host process that contains nothing (tests and CI only).
    executor_runtime: Literal["docker", "subprocess"] = "docker"
    sandbox_image: str = "orqen-sandbox:dev"
    sandbox_network: str = "orqen-sandbox"
    # The proxy as a sandbox container sees it: the relay on the internal network.
    sandbox_proxy_url: str = "http://proxy-relay:8080"

    # The tenant that signed-in users join. Orqen runs one global platform.
    platform_tenant: str = "orqen"
    # A stream message pending this long is presumed lost with its worker and is
    # claimed by another one.
    claim_idle_ms: int = 60_000

    # Submissions one user, and one tenant, may have in the pipeline at once. More wait
    # as WAITING until the watchdog admits them.
    inflight_per_user: int = 2
    inflight_per_tenant: int = 32
    # How often the watchdog sweeps, and how long a QUEUED submission may go without
    # a stream entry before it is re-enqueued.
    watchdog_interval_s: float = 2.0
    requeue_after_s: int = 30


@lru_cache
def get_settings() -> Settings:
    return Settings()
