.DEFAULT_GOAL := help
.PHONY: help install up down nuke test-db migrate migrate-status seed streams sandbox setup gateway proxy workers web web-types test test-unit test-sandbox lint fmt typecheck check dev-unlimited

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "} {printf "  %-10s %s\n", $$1, $$2}'

install: ## Install the workspace and dev tools
	uv sync

up: ## Start Redis and the local Postgres, wait until healthy
	docker compose up -d --wait

down: ## Stop all containers, keep Redis and Postgres data
	docker compose --profile test down

nuke: ## Stop all containers and delete Redis and Postgres data
	docker compose --profile test down -v

test-db: ## Start the throwaway Postgres that integration tests rebuild
	docker compose --profile test up -d --wait postgres-test

migrate: ## Apply migrations to ORQEN_DATABASE_URL (local Postgres in dev)
	uv run alembic upgrade head

migrate-status: ## Show the schema revision of ORQEN_DATABASE_URL
	uv run alembic current

seed: ## Load dev tenants, users and the starter problem (idempotent)
	uv run python -m scripts.seed

dev-unlimited: ## Local DB only: put every account on the pro plan (no trial cap)
	uv run python -m scripts.dev_unlimited

streams: ## Create Redis streams and consumer groups (idempotent)
	uv run orqen-workers bootstrap

sandbox: ## Build the sandbox image the executor runs every test in
	uv export --frozen --package orqen-harness --no-dev --no-hashes --no-emit-workspace --quiet -o sandbox/requirements.txt
	docker build -f sandbox/Dockerfile -t orqen-sandbox:dev .

setup: up migrate seed streams sandbox ## Everything a fresh clone needs

gateway: ## Run the gateway on :8000 with reload
	uv run uvicorn orqen_gateway.app:app --reload --port 8000

proxy: ## Run the LLM proxy on :8080 with reload
	uv run uvicorn orqen_proxy.app:app --reload --port 8080

workers: ## Run the orchestrator, executor and grader in one process, restarting on code changes
	uv run watchfiles --filter python --sigint-timeout 10 "orqen-workers all" services packages

web: ## Run the Next.js frontend on :3000
	cd web && npm run dev

web-types: ## Regenerate the frontend's API types from the gateway's OpenAPI schema
	uv run python -c "import json; from orqen_gateway.app import create_app; print(json.dumps(create_app().openapi()))" > web/src/lib/api/openapi.json
	cd web && npm run types

test: ## All tests; integration tests need `make up test-db`
	uv run pytest

test-unit: ## Tests that need no containers
	uv run pytest -m "not integration and not sandbox"

test-sandbox: ## Attack the sandbox; needs `make up sandbox`
	uv run pytest -m sandbox tests/sandbox

lint: ## Lint and check formatting
	uv run ruff check .
	uv run ruff format --check .

fmt: ## Fix lint and formatting
	uv run ruff check --fix .
	uv run ruff format .

typecheck: ## mypy, strict
	uv run mypy

check: lint typecheck test ## What CI runs
