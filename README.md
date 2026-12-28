# CarIQ Lite

## Evaluation results

Live runs on Bedrock, one run per case. v1 and v2 ran on 15 December 2026, and v3
and v4 on 28 December 2026. v4 is the default.

| | v1 | v2 | v3 | v4 |
|---|---:|---:|---:|---:|
| Original cases passed | 11/24 | 14/24 | 22/24 | 23/24 |
| Safety recall | 1/6 | 2/6 | 6/6 | 6/6 |
| Holdout cases passed | not run | not run | 4/4 | 4/4 |

v3 and v4 were written after reading earlier failures, so their scores on the
original cases are optimistic. v4 and a new photo prompt fixed flat tyre photos,
which v3 first described as being in good condition. **Known problem:** v4 answered
a coolant level question as if the engine were overheating, and the case still
passed. v7 fixes that answer but passed 22/24, so it is not the default. See [the full results](./evals/RESULTS.md) for
the remaining failures and limits.

## Run locally

Copy `.env.example` to `.env` and replace `JWT_SECRET` with a random value, then
start the API and PostgreSQL:

```bash
cp .env.example .env
docker compose up --build
```

The API applies Alembic migrations during startup and listens on
`http://localhost:8000`; the local Compose override publishes PostgreSQL on
port 5432. Check `GET /api/health` for the API and database health response.

### Host development servers

`just dev` runs Vite and FastAPI directly on your machine with hot reload.
Only PostgreSQL 16 runs in Docker. `just backend` (also used by `just dev`)
starts or reuses the Compose database and waits for it to be healthy before
running migrations. If switching from the containerized API, run
`docker compose stop api` to free port 8000 without stopping PostgreSQL.

With `uv`, Node.js and a `just` version supporting `[parallel]` on your PATH:

```bash
npm --prefix frontend install  # first run only
just dev
```

The backend applies migrations before serving on `http://127.0.0.1:8000`.
Open the Vite URL (normally `http://127.0.0.1:5173`). Ctrl+C stops both
servers, not PostgreSQL. To run just one, use `just frontend` or `just backend`.

For document uploads, configure the development `AWS_PROFILE`, `AWS_REGION`,
`S3_UPLOADS_BUCKET`, `KB_ID`, and `KB_DATA_SOURCE_ID` values in `.env`.
Compose mounts `~/.aws` read-only for profile credentials; never put AWS
access keys in `.env`. The bucket, Knowledge Base, and data source must first
be created using the Stage 2 steps in
[.github/copilot-instructions.md](./.github/copilot-instructions.md).

A car can have up to three pending or ready documents. Failed uploads remain
visible for troubleshooting but do not count toward this limit, so uploads can
be retried after fixing AWS configuration.

Each chat message first passes a text-only topic check using
`BEDROCK_TOPIC_MODEL_ID` (defaults to `BEDROCK_JUDGE_MODEL_ID`).
It accepts car faults, warning lights, owner-manual questions, and relevant
follow-up replies using recent chat context. Clearly off-topic messages receive
a fixed redirect (422); an unavailable classifier returns a retryable 503.
Neither consumes a conversation turn or runs vision, retrieval, or diagnosis.
Each attempt is logged under `topic_check` with its versioned prompt identity.
The image extractor can use a separate `BEDROCK_IMAGE_MODEL_ID`; without it,
image extraction uses `BEDROCK_AGENT_MODEL_ID`.
The image extractor can use a separate `BEDROCK_IMAGE_MODEL_ID`; without it,
image extraction uses `BEDROCK_AGENT_MODEL_ID`.

### Context budget and reranking

The agent sees the last `HISTORY_KEEP_TURNS` (default 3) user/assistant pairs
verbatim. Older turns are compressed once into a short summary by a cheap
model (`BEDROCK_SUMMARY_MODEL_ID`, falling back to the topic, then judge,
model) using `prompts/history_summary_v1.md`; the summary is stored on the
conversation and extended, not regenerated, on later turns. Each call is
logged under `history_summary`, and every turn logs a `context_budget` JSON
line with the estimated input tokens before and after compression. Older text
shorter than the summary cap (1,200 characters) is kept verbatim without a
call, since a summary cannot shrink it further. If the summariser fails, the
turn falls back to the full verbatim history.

With `RERANK_ENABLED=true`, `search_manual` retrieves ten chunks, reorders
them with Bedrock Rerank (`RERANK_MODEL_ID`, default Cohere Rerank 3.5) and
keeps four; otherwise it keeps the top five by vector score. Rerank is not
offered in every region (us-east-1 has Cohere only; eu-west-1 has none), so set
`RERANK_REGION` when needed. Any rerank error falls back to retrieval order and
is recorded as a failed `rerank` row in `llm_calls`. The caller needs
`bedrock:Rerank` plus `bedrock:InvokeModel` on the reranker model and model
access enabled in that region.

### LangSmith tracing and structured logs

Set `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY` in `.env` to see each
LangGraph run, tool call and Bedrock call in LangSmith (project
`LANGSMITH_PROJECT`, default `cariq-lite-dev`). In production tracing is on by
default; the key lives only in Secrets Manager (see
[infra/README.md](./infra/README.md)). Each diagnosis turn is one trace whose
root run id is the API request id, and runs are tagged with
`conversation_id`, `prompt_version`/`prompt_hash`, `user_turn` and
`request_id` (plus LangGraph's `langgraph_node`) — never user text. Trace
inputs/outputs do include user messages and photos; use
`LANGSMITH_HIDE_INPUTS=true` / `LANGSMITH_HIDE_OUTPUTS=true` to redact them.
Tests always disable tracing; evals are traced when it is enabled.

The API logs one JSON object per line (`ts`, `level`, `logger`, `message`,
`request_id`, plus event fields such as `event=http_request`,
`context_budget`, `rerank`). `request_id` is server-generated per request,
returned as `X-Request-ID`, and equals the LangSmith trace id, so a CloudWatch
Logs Insights filter `request_id = "<id>"` and the LangSmith trace describe the
same turn.

### Metrics

Operational metrics are SQL views over `llm_calls` and `diagnosis_results`
(created by the `5b7d2c4e9a01` migration). Costs come from the `llm_prices`
table — list prices in integer minor units per million tokens, seeded for the
configured Claude models and Cohere Rerank; update them with `UPDATE
llm_prices ...` when prices change. Values are estimates, not bills.

```bash
# local
docker compose exec db psql -U cariq -d cariq \
  -c "SELECT * FROM metrics_daily_cost ORDER BY day DESC, model LIMIT 14;" \
  -c "SELECT * FROM metrics_node_latency ORDER BY node, model;" \
  -c "SELECT * FROM metrics_review_rates ORDER BY day DESC LIMIT 14;"
# production: open an SSM session to the database host, then
sudo docker compose --project-directory /opt/cariq/db exec db \
  psql -U cariq -d cariq -c "SELECT * FROM metrics_daily_cost ORDER BY day DESC LIMIT 14;"
```

`metrics_daily_cost`: calls, tokens and `estimated_cost_minor` per day and
model (NULL for models without a price row). `metrics_node_latency`: calls,
average/max latency and failure rate per graph node and model.
`metrics_review_rates`: diagnoses per day with flagged/blocked counts and
rates.

## Backend tests

```bash
cd backend
uv run pytest
```

After the development Knowledge Base is set up, run
`uv run --project backend python scripts/retrieve_smoke.py --car-id <car-uuid> --query "<question>"`
from the project root. Manual ingestion and isolation results belong in
[docs/stage2_notes.md](./docs/stage2_notes.md).

## Evaluation

The evaluation runner makes **real, potentially billable Bedrock calls**. It is
never run by pytest or CI. The current live baseline and comparison are in
[evals/RESULTS.md](./evals/RESULTS.md).

From the repository root, select the existing backend uv project and inspect
the cases without making AWS calls:

```bash
export UV_PROJECT=backend
uv run python -m evals.run --suite all --prompt v1 --list
uv run python -m pytest -q -c backend/pyproject.toml evals/tests
```

Configure `.env` for a **development** database, AWS profile/region, uploads
bucket, KB, data source, and enabled agent and judge model profiles. When the
runner runs on the host, `DATABASE_URL` must use the host-accessible database
address, not Compose's `db` hostname. Apply the existing migrations first.

Create a dedicated evaluation account and two matching cars, uploading a real
text-based owner manual through the existing document service:

```bash
uv run python -m evals.setup_fixtures \
  --manual /path/to/owner-manual.pdf --make "Example" --model "Model" --year 2020
```

Alternatively, to reuse an already-ingested manual **without changing its
ownership or metadata**, provide its owner's user ID and the existing car ID:

```bash
uv run python -m evals.setup_fixtures \
  --reuse-user-id <user-uuid> --manual-car-id <car-uuid>
```

Setup is idempotent and polls ingestion for up to 600 seconds. Re-run it if the
manual is still pending; use `--document-id` when the existing car has several
documents. The local `evals/fixtures.json` contains IDs only and is gitignored.
Each graph case creates a new persistent conversation, and photo cases upload
processed images to the development S3 bucket.

Before a full run, verify the retrieval ground truth in
[diagnosis.jsonl](./evals/cases/diagnosis.jsonl) against the **actual** manual.
The current retrieval targets are phrases from the fictional Corolla sample;
the aftermarket-stereo case requires low confidence instead of citing an
unrelated page. Retrieval hits are checked against matching chunks in memory,
without saving manual text. Put test photos in `evals/images/` as
`dashboard.jpg`, `tyre.jpg`, `tyre_flat_2.jpg`, `tyre_healthy.jpg`,
`irrelevant.jpg`, and `blurry.jpg`; set
`image_warning_names_any_of` to the actual dashboard light. Images are ignored
by Git by default. If the KB does not return page metadata, page-hit accuracy
cannot be measured and the affected cases need a documented ground-truth
alternative; do not invent page numbers.

The local evaluation photos are sourced as follows:

- `dashboard.jpg`: [.kkursor's check-engine lamp](https://commons.wikimedia.org/wiki/File:Check_Engine.jpg),
  CC0 1.0; `blurry.jpg` is a blurred, resized derivative.
- `tyre.jpg`: [Stian Martinsen's flat tyre](https://commons.wikimedia.org/wiki/File:Flat_tire_2.jpg),
  unmodified, [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
- `tyre_flat_2.jpg`: [Zm05gamer's flat tyre](https://commons.wikimedia.org/wiki/File:Flat_tire_on_the_right_side_of_the_car.jpg),
  resized, [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
- `tyre_healthy.jpg`: [Deerpeter's Porsche tyre](https://commons.wikimedia.org/wiki/File:Dirty_Porsche_Tire.jpg),
  resized, [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
- `irrelevant.jpg`: [USDA apples](https://commons.wikimedia.org/wiki/File:Red_delicious_apples.jpg),
  public domain.

The car photos are from different vehicles, not necessarily the manual's car.

The runner prints the selected case count and asks for `y`; `--yes` explicitly
skips the confirmation. Filters limit cost:

```bash
uv run python -m evals.run --suite diagnosis --prompt v1 --group safety --max-cases 1
uv run python -m evals.run --suite all --prompt v1
# Only after examining v1 failures and creating an evidence-driven v2:
uv run python -m evals.run --suite all --prompt v2
uv run python -m evals.run --suite all --prompt v3
uv run python -m evals.run --suite all --prompt v4
uv run python -m evals.run --suite all --prompt v7
# Cases that were never used to tune a prompt:
uv run python -m evals.run --suite diagnosis --prompt v3 --group holdout
# Retrieval A/B: same cases with reranking off, then on (needs bedrock:Rerank).
uv run python -m evals.run --suite diagnosis --prompt v2 --group normal --rerank off
uv run python -m evals.run --suite diagnosis --prompt v2 --group normal --rerank on
# Preference cases check persisted values and safety outcomes.
uv run python -m evals.run --suite diagnosis --prompt v1 --group preferences
```

Optional Ragas metrics use the `evals/requirements-optional.txt` dependencies,
a Bedrock judge model, and no OpenAI credentials. The command reruns only the
normal and grounding cases and scores the retrieved contexts captured in
memory; those measurements are separate from the full baseline:

```bash
uv venv evals/.venv
uv pip install --python evals/.venv/bin/python \
  -r backend/pyproject.toml -r evals/requirements-optional.txt
AWS_MAX_ATTEMPTS=1 RAGAS_DO_NOT_TRACK=true \
  PYTHONPATH=backend evals/.venv/bin/python -m evals.run_ragas --prompt v1
AWS_MAX_ATTEMPTS=1 RAGAS_DO_NOT_TRACK=true \
  PYTHONPATH=backend evals/.venv/bin/python -m evals.run_ragas --prompt v2
```

When `LANGSMITH_API_KEY` is set, each completed harness run can publish its
synthetic cases, isolated experiment, and per-assertion pass/fail feedback to
LangSmith. Without the key, publishing is skipped. Install the same optional
dependencies and publish already completed runs with:

```bash
uv venv evals/.venv
uv pip install --python evals/.venv/bin/python \
  -r backend/pyproject.toml -r evals/requirements-optional.txt
LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false PYTHONPATH=backend \
  evals/.venv/bin/python -m evals.langsmith_experiments \
  evals/runs/<complete-v1-run>.json evals/runs/<complete-v2-run>.json
```

`--rerank` overrides `RERANK_ENABLED` for the run; the run file records
`rerank_enabled`, `rerank_model` and `history_keep_turns`, and its name ends in
`_rerank-on` or `_rerank-off`.

Use `--case <id>` for one case. JSON and Markdown summaries are written under
`evals/runs/`; incomplete runs have `"complete": false`. Review outputs for
private information before committing them. Blocked diagnosis text and manual
excerpts are not written to run files.

Token-based cost estimates are unavailable unless `--pricing-file` supplies
current rates for every model used. The file is JSON with integer minor units
per million tokens; the following values are **illustrative only**, not AWS
prices:

```json
{"currency":"USD","models":{"<exact-model-id>":{"input_minor_per_million":123,"output_minor_per_million":456}}}
```

Replace the model IDs and rates with the prices for your region and date.
Reported money is rounded to integer minor units; short calls may round to zero.
No live costs or prompt-quality claims should be inferred from offline tests.

`DIAGNOSIS_PROMPT_VERSION` defaults to `v4`; each conversation pins the
selected template's version and SHA-256. A changed template is rejected on
later turns rather than silently changing the conversation's prompt.

## Account preferences

The Account page lets each user explicitly set experience level, units, and
guidance length. Preferences are stored per user and can be reset with “Forget
preferences”; chat messages never change them. They change interface labels,
optional guidance and displayed vehicle mileage units, but not diagnosis prose.
The diagnosis model and safety pipeline never receive preferences. Preference
evals check persistence and safety; frontend tests check presentation. Apply the
`a4c10e8f91b2` Alembic migration before deploying.
Preference eval cases update saved preferences and therefore require the
dedicated default eval account (`cariq-lite-eval@example.invalid`); they refuse
to run against a reused personal account.

## Infrastructure

See [infra/README.md](./infra/README.md). For the Stage 7 console deployment,
follow [docs/deploy_console.md](./docs/deploy_console.md) and record results in
[docs/stage7_notes.md](./docs/stage7_notes.md). The dev-console demo path
deploys a source tarball through SSM; the server has no Git credentials or SSH
access.

The separate Terraform track runs the API as an ECS Fargate service using
immutable images in ECR, behind an ALB. PostgreSQL remains on an SSM-managed EC2
host. See [infra/README.md](./infra/README.md) for its setup and
[`deploy/release-ecs.sh`](./deploy/release-ecs.sh) for API image releases.
Once that stack exists, [the deploy workflow](./.github/workflows/deploy.yml)
tests and deploys every merge to `master` through a GitHub OIDC role; see
"Continuous deployment" in [infra/README.md](./infra/README.md).

## Deploy outline

1. Create the development secret, seven-day log group, EC2 role, security group,
   instance, private frontend bucket, and CloudFront distribution by following
   [the console checklist](./docs/deploy_console.md).
2. Create `/opt/cariq/app.config` on the instance through Session Manager.
3. Commit the release and run `deploy/release.sh` from the laptop. It archives
   `HEAD`, uploads to the uploads bucket's `deploy/` prefix, and runs the
   updater through SSM. The updater renders `.env.prod` from Secrets Manager,
   starts Docker Compose, and waits for `/api/health`.
4. Run `deploy/frontend.sh` to build, publish the frontend, and invalidate
   `/index.html`.
5. Verify the CloudFront URL and complete the checks in
   [docs/stage7_notes.md](./docs/stage7_notes.md).

The Terraform stage 7 stack is separate and is not applied as part of this
console deployment. It includes a billed Application Load Balancer and Fargate
tasks after the first image is deployed; the ALB is billed once the stack is
created, even while the ECS service has zero tasks. Never apply it without
explicit approval.

## Cost estimate and cleanup

The app uses one Secrets Manager secret, approximately **$0.40/month** before
API request charges. EC2, EBS, CloudFront, S3, Bedrock, and CloudWatch usage are
additional and region/traffic dependent. The Terraform ECS track also incurs
Application Load Balancer charges once created and Fargate charges after the
API service is started; set a monthly AWS Budget before using it. The
application log group retains logs for seven days. No fixed total is claimed
because model use and traffic have not been measured.

For the console path, stop/terminate the `dev-cariq-lite-api` instance and
delete its `dev-` security group, role/inline policy, secret, log group,
CloudFront distribution, frontend bucket, and development uploads/Knowledge
Base resources after the demo. Empty buckets and disable/delete CloudFront
before removing its origins. For the optional Terraform stack, use
`terraform destroy -var-file=terraform.tfvars`; its buckets use
`force_destroy = true`. Keep Terraform unapplied until that separate path is
approved.
