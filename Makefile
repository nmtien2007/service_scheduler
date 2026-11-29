.DEFAULT_GOAL := help
.PHONY: help install lock migrate migrate-status seed reseed db-reset run test test-concurrency lint format check clean

UV   ?= uv
DB   ?= scheduler.db
PORT ?= 8000
HOST ?= 127.0.0.1
export DATABASE_PATH := $(DB)

help: ## List targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-18s %s\n", $$1, $$2}'

install: ## Create .venv and install dependencies (uv sync)
	$(UV) sync

lock: ## Refresh uv.lock
	$(UV) lock

migrate: ## Apply pending DB migrations
	$(UV) run python -m app.db.migrate

migrate-status: ## Show applied and pending migrations
	$(UV) run python -m app.db.migrate --status

seed: ## Migrate, then load mock data
	$(UV) run python -m app.db.seed

reseed: ## Wipe rows and reload mock data
	$(UV) run python -m app.db.seed --reset

db-reset: ## Delete the DB file, then seed
	rm -f $(DB) $(DB)-wal $(DB)-shm
	$(MAKE) seed

run: migrate ## Run the API with auto-reload
	$(UV) run uvicorn app.main:app --reload --host $(HOST) --port $(PORT)

test: ## Run all tests
	$(UV) run pytest -q

test-concurrency: ## Run concurrency tests only
	$(UV) run pytest -q -m concurrency

lint: ## Ruff lint and format check
	$(UV) run ruff check .
	$(UV) run ruff format --check .

format: ## Auto-fix lint and format
	$(UV) run ruff check --fix .
	$(UV) run ruff format .

check: lint test ## CI target

clean: ## Remove caches
	rm -rf .pytest_cache .ruff_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
