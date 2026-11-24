default:
    @just --list

up:
    docker compose up --build -d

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
