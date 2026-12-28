# CarIQ Lite — Shared Coding Agent Context

Shared project guidance for coding agents. Read fully before generating code.
This is a one-week, solo AI-engineering course project: a simplified, chat-only
spin-off of CarIQ. Keep scope tight; do not add features not listed here.

---

## What the app does

A user registers, adds a car, uploads the car's manual (PDF), then chats about a
fault, optionally attaching a photo (e.g. a dashboard warning light). The app
returns a structured diagnosis grounded in the manual, with cited sources, and
flags uncertain or unsafe results for human review.

Course requirements this must demonstrate: own frontend, structured extraction,
an agent selecting and calling tools, image analysis, RAG with visible sources and
visible uncertainty, input/output validation, failure handling, review flags,
evals with documented prompt changes, and AWS deployment (hosting, storage, IAM,
restricted network, secrets, logs, cost estimate, cleanup).

---

## Repo layout

```
backend/          FastAPI app (Python 3.12, uv)
  app/
    api/          routes only — auth, validate, delegate; never query tables
    services/     ALL data access; every user-owned query filters by user_id
    models/       SQLAlchemy 2.0 async models
    schemas/      Pydantic v2 request/response + DiagnosisResult
    agent/        LangGraph graph, nodes, tools
    core/         config, security (JWT), db engine, LLMProvider, logging, llm_pricing
  alembic/
  tests/
prompts/          versioned prompt files (diagnosis, image_extract, safety_judge, topic_check, history_summary)
evals/            eval cases (jsonl) + runner; imports from backend/app, never the reverse
frontend/         React + Vite + TypeScript
infra/            Terraform (written per stage, applied only at the end — see Terraform rules)
docker-compose.yml  local: api + postgres:16
```

---

## Stack (do not substitute)

- Backend: FastAPI, SQLAlchemy 2.0 async + asyncpg, Alembic (async, autogenerate),
  Pydantic v2, uv.
- DB: PostgreSQL 16 in Docker (local and on EC2). No pgvector — retrieval is Bedrock.
- Auth: simple JWT (PyJWT) + bcrypt. Register/login only. No refresh tokens,
  no password reset.
- AI: AWS Bedrock only, via `langchain-aws` (`ChatBedrockConverse`) and boto3.
  Claude for agent, vision and judge by default; the topic checker may use a
  separately configured Bedrock text model. `LLMProvider` is the injection
  boundary; Bedrock is the only configured provider. No direct provider API keys.
- RAG: Bedrock Knowledge Base with S3 Vectors store; S3 data source.
- Orchestration: LangGraph (`StateGraph`). No LangGraph checkpointers — chat
  history lives in our own `messages` table and is loaded per turn.
- Frontend: React + Vite + TypeScript, plain fetch wrapper with bearer token.
- Infra: one EC2 (Amazon Linux 2023, Docker Compose: api + postgres), S3,
  CloudFront, one Secrets Manager secret (JSON: jwt_secret, db_password),
  CloudWatch Logs (awslogs driver), IAM instance role, SSM for shell access.
  Code reaches the instance as a release tarball in S3 (`deploy/` prefix) —
  no git credentials or SSH keys on the server.

---

## Data model (minimal)

- `users` (id uuid, email unique, password_hash, created_at)
- `cars` (id, user_id FK cascade, make, model, year, mileage, created_at)
- `documents` (id, user_id, car_id FK cascade, s3_key, filename,
  status `pending|ready|failed`, ingestion_job_id, error, created_at)
- `conversations` (id, user_id, car_id, status `active|complete|closed`,
  prompt_version, prompt_hash, history_summary nullable,
  history_summary_through int, created_at)
- `messages` (id, conversation_id, role `user|assistant`, content,
  image_s3_key nullable, image_extraction jsonb nullable, created_at) — append-only
- `diagnosis_results` (id, conversation_id, result jsonb, sources jsonb,
  origin, status `ok|flagged|blocked`, needs_review bool, review_reasons jsonb,
  judge_verdict jsonb, judge_prompt_version, judge_prompt_hash,
  safety_filter_matches jsonb, created_at)
- `llm_calls` (id, user_id SET NULL, node, model, prompt_version, prompt_hash,
  input_tokens, output_tokens, cost_pence, latency_ms, status, created_at) — append-only
- `llm_prices` (model = base id without geo prefix, currency,
  input/output minor units per million tokens, per_call minor per thousand) —
  seeded list prices for the `metrics_*` views; no ORM writes
- Views `metrics_daily_cost`, `metrics_node_latency`, `metrics_review_rates`
  (migration `5b7d2c4e9a01`) — read with psql; no admin API

Money is integer minor units (pence/cents) + a `currency` field. Never floats.

---

## Non-negotiable conventions

1. **Ownership:** every service function touching a user-owned table takes
   `user_id` and filters by it in the same query. Use `get_<thing>_or_404`
   dependencies. Return **404 for not-found AND not-owned**, never 403.
2. **Routes never query the DB directly.** Routes → services → models.
3. **Snake_case JSON** everywhere.
4. **Never trust the client for enforcement values.** Step counts, car scope,
   user identity, country all come from the server.
5. **Prompts are files**, versioned (`_v1`, `_v2`), never edited in place once
   evals have run against them. Hash the STATIC template (before context
   injection) with sha256; store version + hash on every conversation and
   `llm_calls` row.
6. **Every LLM call logs to `llm_calls`** in a `finally` block. Logging is
   best-effort: a failed insert must never break the user request.
7. **Bounded retries only.** Structured-output validation: retry once with the
   validation errors in the prompt, then fail. Contradictory safety fields are
   first aligned to the stricter value, never the more lenient one.
8. **Fail fast on programmer errors** (missing prompt placeholder → raise at
   import). **Fail safe on peripheral failures** (telemetry).
9. **JWT:** `algorithms=["HS256"]` locked on decode, `exp` set and verified,
   secret from env/Secrets Manager, bcrypt for passwords.
10. **Config via pydantic-settings**; no secrets in code, Terraform values, or git.
11. **Evals call real Bedrock and cost money.** Never run them from pytest or CI.
    The runner supports `--group`, `--case`, `--max-cases` and prints the case
    count before running.
12. **All API routes are under `/api`** (e.g. `/api/auth/login`, `/api/health`).
    In production CloudFront forwards `/api/*` to the API unchanged and serves
    everything else from the frontend bucket — same origin, so no CORS config.
13. **Frontend renders model text as Markdown without raw HTML** (no
    `rehype-raw`, no `dangerouslySetInnerHTML`) — model output is untrusted.
14. **Logs are JSON lines** via `app/core/logging.py`: use `log_event(logger,
    "<event>", **fields)` for structured events; never log user content or
    secrets. The server-generated `request_id` (ContextVar, `X-Request-ID`) is
    also the LangSmith trace id; LangSmith tags/metadata carry ids and prompt
    versions only.

---

## Agent architecture (LangGraph)

```
START → topic_check → summarise_history → extract_image (skip if no image)
      → agent ⇄ tools   (conditional edge; max 5 steps)
      → validate → citation_check → safety_filter → safety_judge → review_flags → END
```

**Tools:**
- `search_manual(query: str)` — Bedrock KB `Retrieve` (10 candidates) with
  metadata filter `car_id = <from config>`; with `RERANK_ENABLED` Bedrock Rerank
  keeps the top 4 (any error → retrieval order), else top 5 by score. Repeated
  passages from duplicate uploads are dropped first. Returns chunks with id,
  text, source, page (if present).
- `ask_user(question: str)` — TERMINAL. Ends the turn with a clarifying question.
- `submit_diagnosis(result: DiagnosisResult)` — TERMINAL. Input schema is the
  Pydantic model.

**Rules:**
- `topic_check` uses `BEDROCK_TOPIC_MODEL_ID` (falls back to
  `BEDROCK_JUDGE_MODEL_ID`) and the versioned `topic_check_v2.md` prompt to
  classify the latest message with recent chat
  context. Off-topic messages return a fixed 422 redirect; checker failure
  returns a retryable 503. Neither invokes downstream nodes nor persists a
  chat turn or consumes an image slot. Each attempt logs in `llm_calls`.
- `car_id` / `user_id` are passed via `config["configurable"]`, read inside the
  tool. They are NEVER tool arguments the model can see or set.
- `tool_choice` is "any" (every turn must be a tool call). On the final allowed
  step, force `submit_diagnosis` and set `origin="step_forced"`.
- Return a tool_result for EVERY tool_use block in a response.
- Tool errors are returned as error tool_results, not raised.
- The model sees and cites short source ids (`S1`, `S2`, …) assigned per turn by
  the server and deduped by KB chunk id; the server holds the S-id → chunk map.
- Tool transcripts are not persisted; each turn rebuilds context from stored
  user/assistant text only.
- `summarise_history` keeps the last `HISTORY_KEEP_TURNS` pairs verbatim and
  folds older turns into one summary from a cheap model (`history_summary_v1.md`,
  logged to `llm_calls`). The summary and covered-message count are stored on
  the conversation and extended, never regenerated; it is appended to the
  rendered diagnosis prompt (static hash unchanged). Older text within the
  summary cap stays verbatim (no call). Summariser failure keeps verbatim
  history. Log estimated input tokens before/after per turn.
- `summarise_history` keeps the last `HISTORY_KEEP_TURNS` pairs verbatim and
  folds older turns into one summary from a cheap model (`history_summary_v1.md`,
  logged to `llm_calls`). The summary and covered-message count are stored on
  the conversation and extended, never regenerated; it is appended to the
  rendered diagnosis prompt (static hash unchanged). Older text within the
  summary cap stays verbatim (no call). Summariser failure keeps verbatim
  history. Log estimated input tokens before/after per turn.
- State tracks every retrieved chunk id. `citation_check` strips any cited
  source id not in that set and adds a review reason `fabricated_citation`.
- Image extraction is a separate node/call returning a validated
  `ImageExtraction` (image_type, warning_lights with name/colour, visible_text,
  observations, quality, confidence). The diagnosis agent receives it as text
  in context, never raw pixels.
- Messages use multipart `content` (1–2000 characters) plus optional `image`.
  Enforce a 5 MB image cap and at most three images per conversation on the
  server; lock the owned conversation row so concurrent turns cannot bypass
  limits or completion.
- Check JPEG/PNG/WEBP magic bytes, verify with Pillow's decompression-bomb
  protection enabled, apply EXIF orientation, resize the long side to at most
  1568 pixels, and re-encode JPEG at quality 85 without EXIF before S3/Bedrock.
- Image keys are server-generated:
  `images/{user_id}/{conversation_id}/{uuid}.jpg`. Store processed JPEGs in S3,
  and only the key plus validated extraction on the user message. Never persist
  raw image bytes in the DB or re-download old images; reuse stored extraction
  text. Clean up unreferenced uploads on failed turns, logging cleanup failures.
- Image extraction has bounded retries; failure uses a fixed unavailable-photo
  note and `image_unreadable`. Unrelated, low-confidence, and poor-quality
  extractions add review reasons, including on later turns.

**Safety (asymmetric: over-flag OK, under-flag not):**
- Safety categories: brakes, steering, tyres, airbags/SRS, seatbelts,
  structural/suspension, fuel leaks.
- `safety_filter`: deterministic, one-directional (false→true only). On escalate,
  apply the FULL shape: `safety_critical=true`, `difficulty=professional_only`,
  `diy_cost=null`, `recommended_next_step=seek_professional_urgent`, then
  re-validate.
- `safety_judge`: separate LLM call, own prompt, sees only user messages + image
  extraction + final result (not the agent transcript). Returns
  `JudgeVerdict{verdict: pass|escalate|block, issues, reason}`. Never rewrites
  text, never downgrades. Judge failure/timeout → flag for review (fail closed).
- `review_flags` sets `needs_review` when any of: confidence < 40, no chunks
  retrieved, step_forced, fabricated citation stripped, image confidence low,
  judge escalate/block/unavailable.
- Persist status `ok|flagged|blocked`, judge verdict and static prompt identity,
  deterministic safety matches, and stable deduplicated review reasons.
- Dangerous instructions or DIY repair steps in safety-critical explanations
  block the result. Persist the withheld diagnosis internally with `blocked`,
  but return only the fixed server-written fallback and review reasons; do not
  expose diagnosis bodies or sources on later conversation reads. Save only
  the fallback as assistant chat text.
- The judge never rewrites model prose. Only fixed server-written safety text
  (the do-not-drive banner or blocked fallback) may be added by server logic.

---

## Terraform rules (IMPORTANT)

Development uses resources created by hand in the AWS console (prefixed `dev-`).
Terraform in `infra/` is written **incrementally, one stage at a time**, and is
**applied only at the end** to create a fresh stack. Therefore:

- **Never run `terraform apply`** unless explicitly asked. Each stage's
  acceptance criteria are `terraform fmt -check`, `terraform validate`, and a
  clean `terraform plan`.
- All resource names derive from `var.name_prefix` (default `cariq-lite`) so the
  Terraform stack can never collide with `dev-` console resources.
- Globally unique names (S3 buckets) append the account id from
  `data.aws_caller_identity.current`.
- Tags come from `default_tags` on the provider — don't repeat per resource.
- **Secrets:** Terraform creates `aws_secretsmanager_secret` containers ONLY.
  Never create `aws_secretsmanager_secret_version` with real values, never put
  secrets in variables, tfvars, or outputs. Values are set via CLI after apply.
- **Least-privilege IAM:** specific actions on specific ARNs. No `"*"` actions;
  no `"*"` resources unless the API genuinely requires it (comment why).
- S3: public access block on every bucket, SSE enabled, `force_destroy = true`
  (so `terraform destroy` is the cleanup story).
- CloudWatch log groups get an explicit `retention_in_days`.
- Local state. `*.tfstate*`, `.terraform/`, `*.tfvars` are gitignored;
  `terraform.tfvars.example` is committed.
- File layout: `versions.tf`, `variables.tf`, `main.tf` (data sources/locals),
  one file per concern (`s3.tf`, `budget.tf`, `iam.tf`, `bedrock_kb.tf`,
  `cloudfront.tf`, `ec2.tf`, `secrets.tf`, `logs.tf`), `outputs.tf`.
- If a resource isn't supported by the AWS provider version (e.g. S3 Vectors,
  Bedrock KB), say so, use the `awscc` provider if it supports it, otherwise
  accept the ID as a variable and document the manual step in `infra/README.md`.
- Every stage that adds infra updates `infra/README.md` (what was added, why).

**Terraform added per stage:**
| Stage | Adds |
|---|---|
| 1 | provider, variables, uploads bucket, budget alert |
| 2 | S3 Vectors bucket/index, KB IAM role, Knowledge Base, S3 data source + chunking |
| 3 | app IAM policy: Converse/InvokeModel on specific model ARNs, KB Retrieve + StartIngestionJob + GetIngestionJob |
| 4–5 | none |
| 6 | frontend bucket, CloudFront (OAC) + `/api/*` behaviour to EC2 origin |
| 7 | ECR API images, ECS Fargate service behind an ALB (CloudFront-only ingress), PostgreSQL-only EC2 host (SSM, no SSH), task/instance IAM, secrets container, log group |
| 10 | `rerank_enabled` gate: `bedrock:Rerank` + `InvokeModel` on the reranker model ARN, `RERANK_*` task env |
| 11 | `langsmith_tracing` on by default (key name only; value via CLI), structured-log docs |
| 10 | `rerank_enabled` gate: `bedrock:Rerank` + `InvokeModel` on the reranker model ARN, `RERANK_*` task env |
| 11 | `langsmith_tracing` on by default (key name only; value via CLI), structured-log docs |

---

## Build stages (one commit each; acceptance criteria = commit trigger)

1. Skeleton: compose, FastAPI `/health`, JWT auth, cars CRUD, Alembic. TF stage 1.
2. Documents: upload PDF → S3 (+ `.metadata.json` with car_id/user_id) →
   StartIngestionJob → poll status. TF stage 2.
3. Agent: LangGraph graph, tools, `DiagnosisResult`, validate + retry. TF stage 3.
4. Image extraction, citation check, safety filter, safety judge, review flags.
5. Evals: cases (normal, no-manual, irrelevant photo, safety, injection),
   runner, prompt v1→v2 comparison in `evals/RESULTS.md`.
6. Frontend: login, cars, upload + status, chat with photo, result card with
   sources and needs-review badge. TF stage 6.
7. Deploy: use the documented `dev-` console path for the demo, write and
   validate Terraform stage 7 without applying it unless explicitly approved,
   then run the deployment smoke tests and document costs + cleanup.
10. Context: history summary budget (stored per conversation), Bedrock Rerank
    behind `RERANK_ENABLED` with fail-safe fallback, `--rerank on|off` eval
    comparison in `evals/RESULTS.md`. TF stage 10.
11. Observability: LangSmith tracing in prod via Secrets Manager with runs
    tagged by conversation_id/prompt_version/node (ids only, never user
    content), structured JSON logs with a `request_id` equal to the LangSmith
    trace id, metrics SQL views (`metrics_*`) documented in the README.
10. Context: history summary budget (stored per conversation), Bedrock Rerank
    behind `RERANK_ENABLED` with fail-safe fallback, `--rerank on|off` eval
    comparison in `evals/RESULTS.md`. TF stage 10.
11. Observability: LangSmith tracing in prod via Secrets Manager with runs
    tagged by conversation_id/prompt_version/node (ids only, never user
    content), structured JSON logs with a `request_id` equal to the LangSmith
    trace id, metrics SQL views (`metrics_*`) documented in the README.

## Out of scope — do not build

Quotas, payments, maintenance reminders, garage finder, SSE/streaming,
refresh tokens, password reset, review-queue page, OCR for scanned PDFs,
LangGraph checkpointers, pgvector.
