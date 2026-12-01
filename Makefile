.PHONY: up down migrate worker test test-unit eval-rag lint mypy lint-frontend typecheck-frontend test-frontend format build-frontend

up:
	docker compose up -d --build

down:
	docker compose down

migrate:
	cd backend && alembic upgrade head

worker:
	cd backend && PYTHONPATH=. python -m app.worker

test-unit:
	cd backend && EMBEDDING_PROVIDER=test_deterministic PYTHONPATH=. pytest --noconftest tests/test_unit_core.py -v

test:
	docker compose up -d db
	@echo "Waiting for Postgres..."
	@until docker compose exec -T db pg_isready -U peblo -d peblo >/dev/null 2>&1; do sleep 1; done
	cd backend && TEST_DATABASE_URL="postgresql+psycopg://peblo:peblo@localhost:5432/peblo" PYTHONPATH=. pytest tests/ -v --cov=app --cov-report=term-missing

eval-rag:
	cd backend && PYTHONPATH=. python evals/evaluate_rag.py --k 3

lint:
	ruff check backend/ api/ scripts/

mypy:
	cd backend && mypy app/ --ignore-missing-imports --no-strict-optional

lint-frontend:
	cd frontend && npm run lint

typecheck-frontend:
	cd frontend && npm run typecheck

test-frontend:
	cd frontend && npm test

format:
	ruff format backend/ api/ scripts/

build-frontend:
	cd frontend && npm run build
