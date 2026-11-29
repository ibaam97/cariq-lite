default:
    @just --list

up:
    docker compose up --build -d

# Run both application servers on the host.
[parallel]
dev: backend frontend

db:
    docker compose up -d --wait db

backend: db
    cd backend && uv run --locked --env-file ../.env python ../scripts/dev_api.py

down:
    docker compose down

logs:
    docker compose logs -f api

health:
    curl --fail http://localhost:8000/api/health

test:
    cd backend && uv run pytest

frontend:
    npm --prefix frontend run dev -- --host 127.0.0.1

frontend-build:
    npm --prefix frontend run build

frontend-test:
    npm --prefix frontend test

frontend-lint:
    npm --prefix frontend run lint
