.PHONY: test lint lint-fix migrate up down

test:
	cd backend && pytest

lint:
	cd backend && ruff check . && ruff format --check .

lint-fix:
	cd backend && ruff check --fix . && ruff format .

migrate:
	cd backend && alembic upgrade head

up: migrate
	cd backend && uvicorn app.main:app --reload

down:
	@echo "Nothing to tear down yet -- Ctrl-C the 'make up' process. 'docker-compose down' lands in Phase 2 (docs/BUILD_PLAN.md)."
