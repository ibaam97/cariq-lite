# CarIQ Lite

## Run locally

Copy `.env.example` to `.env` and replace `JWT_SECRET` with a random value, then
start the API and PostgreSQL:

```bash
cp .env.example .env
docker compose up --build
```

The API applies Alembic migrations during startup and listens on
`http://localhost:8000`; the local Compose override publishes PostgreSQL on
port 5432. Check `GET /health` for the API health response.

For document uploads, configure the development `AWS_PROFILE`, `AWS_REGION`,
`S3_UPLOADS_BUCKET`, `KB_ID`, and `KB_DATA_SOURCE_ID` values in `.env`.
Compose mounts `~/.aws` read-only for profile credentials; never put AWS
access keys in `.env`. The bucket, Knowledge Base, and data source must first
be created using the Stage 2 steps in
[.github/copilot-instructions.md](./.github/copilot-instructions.md).

## Backend tests

```bash
cd backend
uv run pytest
```

After the development Knowledge Base is set up, run
`uv run --project backend python scripts/retrieve_smoke.py --car-id <car-uuid> --query "<question>"`
from the project root. Manual ingestion and isolation results belong in
[docs/stage2_notes.md](./docs/stage2_notes.md).

## Infrastructure

See [infra/README.md](./infra/README.md). Terraform files are authored by stage
and reviewed with `terraform plan`; do not apply before the final deploy stage.
