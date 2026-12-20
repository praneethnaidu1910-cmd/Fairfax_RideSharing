.PHONY: test lint lint-fix migrate dev up down logs

test:
	cd backend && pytest

lint:
	cd backend && ruff check . && ruff format --check .

lint-fix:
	cd backend && ruff check --fix . && ruff format .

migrate:
	cd backend && alembic upgrade head

# Bare-metal run against your own local Postgres -- see README's
# "Running locally". `make up`/`make down` below run the full containerized
# stack (Postgres, migrate, api, web) instead.
dev: migrate
	cd backend && uvicorn app.main:app --reload

up:
	docker compose up --build -d

down:
	docker compose down

logs:
	docker compose logs -f
