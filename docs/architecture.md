# CarIQ Lite architecture

## 1. Purpose and scope

CarIQ Lite is a chat-first vehicle troubleshooting service. A signed-in driver
registers a car, uploads its owner manual, and asks about a symptom. The service
retrieves relevant passages from that car's manual, runs a bounded tool-using
diagnosis workflow, and returns a structured result with source references and
uncertainty/review indicators. Stage 4 adds image analysis, citation verification,
deterministic safety escalation, and an independent safety judge.

The repository currently contains the API, database models and migrations,
agent and safety pipeline through Stage 4, AWS/Terraform resources through Stage
3 (Stage 4 needs no new resources), and automated tests. The
React/Vite frontend and later deployment stages are not present yet. The
authoritative project constraints are in
[`.github/copilot-instructions.md`](../.github/copilot-instructions.md).

## 2. Architectural principles

- **API routes orchestrate; services own data access.** Routes authenticate,
  validate request shape, resolve ownership and delegate. SQLAlchemy queries
  live in services.
- **Ownership is part of every data access boundary.** A user-owned record is
  queried with its `user_id`; another user's resource is indistinguishable from
  a missing one and returns 404.
- **PostgreSQL is the system of record.** It stores users, cars, document
  ingestion status, conversation history, diagnosis results, and LLM telemetry.
  Chat history is loaded from PostgreSQL for each turn; LangGraph checkpointers
  are intentionally not used.
- **S3 stores files; Bedrock owns retrieval and model inference.** Manuals are
  indexed by a Bedrock Knowledge Base backed by S3 Vectors. Car isolation is
  enforced in the retrieval filter.
- **The model proposes; server code enforces.** Tool arguments cannot select a
  user or car. Pydantic validates structured outputs, and deterministic checks
  enforce citation and safety constraints.
- **Failures should not masquerade as success.** Invalid files fail before
  storage, failed diagnosis turns do not become conversation history, AWS
  errors are mapped to generic client responses, and telemetry is best-effort.
- **Prompts are versioned data.** The static template is hashed before context
  is inserted. Conversation and LLM-call records capture the prompt version
  and hash for auditability.

## 3. System context and containers

```mermaid
flowchart LR
    Driver[Driver / future web client]
    API[FastAPI API]
    DB[(PostgreSQL 16)]
    S3[(Private S3 uploads bucket)]
    KB[Bedrock Knowledge Base]
    Vectors[(S3 Vectors index)]
    Claude[Bedrock Claude models]

    Driver -->|HTTPS / bearer JWT| API
    API -->|SQLAlchemy async| DB
    API -->|manuals, metadata, images| S3
    S3 -->|manuals/ data source| KB
    KB -->|embeddings and chunks| Vectors
    API -->|Retrieve with car_id filter| KB
    API -->|Converse / vision / judge| Claude
```

### Runtime containers

| Container | Responsibility | State or dependencies |
|---|---|---|
| FastAPI process | Authentication, validation, ownership-aware routing, conversation coordination | Reads configuration from environment / `.env`; uses PostgreSQL, S3, and Bedrock |
| PostgreSQL 16 | Durable identities, cars, documents, conversations, messages, diagnoses, and LLM-call records | Local Docker named volume; PostgreSQL on the eventual EC2 stack |
| S3 uploads bucket | Original manuals, Bedrock metadata sidecars, and processed chat photos | Private, encrypted, public-access blocked |
| Bedrock Knowledge Base | Ingestes manuals and serves similarity retrieval | S3 data source is restricted to `manuals/`; metadata carries car/user/document identifiers |
| S3 Vectors | Vector index used by the Knowledge Base | 1024-dimensional Titan Text Embeddings V2 vectors |
| Bedrock Claude | Diagnosis, image extraction, and safety-judge inference | AWS credentials/profile locally; scoped IAM role in deployment |

`docker-compose.yml` runs the API and PostgreSQL. The local-only
`docker-compose.override.yml` publishes PostgreSQL on port 5432. The API reads
`DATABASE_URL`, `JWT_SECRET`, AWS region/profile, bucket and Knowledge Base
settings from its environment.

## 4. Backend layering

```mermaid
flowchart TB
    Client[HTTP client]
    Routes[app/api]
    Deps[app/api/deps.py]
    Schemas[app/schemas]
    Services[app/services]
    Models[app/models]
    Core[app/core]
    External[AWS SDK / Bedrock / S3]
    Database[(PostgreSQL)]

    Client --> Routes
    Routes --> Deps
    Routes --> Schemas
    Routes --> Services
    Services --> Models
    Services --> Core
    Services --> External
    Services --> Database
    Core --> Database
```

- **`app/api/`** defines HTTP endpoints and response codes. For example,
  `auth.py`, `cars.py`, `documents.py`, and `conversations.py` do not issue
  table queries directly.
- **`app/api/deps.py`** resolves an owned car or conversation through the
  corresponding service and returns 404 for both missing and non-owned IDs.
- **`app/schemas/`** defines Pydantic request/response contracts, including the
  diagnosis result and (Stage 4) image extraction and safety-judge verdict.
- **`app/services/`** owns SQL queries, persistence, S3 operations, Bedrock
  ingestion/retrieval wrappers, image upload validation, and LLM telemetry.
- **`app/models/`** defines SQLAlchemy 2.0 async entities and relationships.
- **`app/core/`** owns configuration, the async engine/session dependency, JWT
  and password security, AWS session setup, the `LLMProvider` protocol with its
  Bedrock implementation, and logging/pricing helpers.
- **`app/agent/`** owns the LangGraph workflow, model calls, prompt rendering,
  retrieval, citation and safety nodes.
- **`backend/alembic/`** owns the ordered schema history. The application does
  not create production tables at startup; Compose applies migrations before
  launching Uvicorn.

The API uses one async SQLAlchemy engine and a session-per-request dependency.
LLM telemetry uses its own short-lived session so a telemetry failure does not
roll back or fail the user's request.

## 5. Identity, ownership, and API surface

Registration hashes passwords with bcrypt. Login verifies the hash and returns
a 60-minute JWT. Token decoding pins `HS256`, requires `sub` and `exp`, verifies
expiry, and resolves the user from the database. Protected routes use the
resulting user ID; clients never provide it as an authorization control.

The main API surfaces are:

| Endpoint | Purpose |
|---|---|
| `GET /api/health` | Unauthenticated database readiness check; returns 503 when the database is unavailable |
| `POST /api/auth/register`, `POST /api/auth/login` | Create an account or obtain a bearer token |
| `GET/POST /api/cars`, `GET/PATCH/DELETE /api/cars/{car_id}` | User-owned car CRUD |
| `POST /api/cars/{car_id}/documents` | Validate a PDF, store it and begin Knowledge Base ingestion |
| `GET /api/cars/{car_id}/documents` | List a user's documents for an owned car |
| `GET /api/cars/{car_id}/documents/{document_id}` | Refresh and return ingestion status |
| `DELETE /api/cars/{car_id}/documents/{document_id}` | Remove the S3 objects and document record |
| `POST /api/cars/{car_id}/conversations` | Create a prompt-versioned conversation for an owned car |
| `POST /api/conversations/{conversation_id}/messages` | Run one diagnosis turn with required multipart `content` and an optional `image` file |
| `GET /api/conversations/{conversation_id}` | Retrieve the owned conversation and its persisted messages/result |

Conversation message bodies are constrained to 1–2000 characters. Message
requests are authenticated and resolved against the conversation owner before
the graph is invoked. Cross-user access returns 404, never 403.

## 6. Persistence model

```mermaid
erDiagram
    USERS ||--o{ CARS : owns
    USERS ||--o{ DOCUMENTS : uploads
    CARS ||--o{ DOCUMENTS : has
    USERS ||--o{ CONVERSATIONS : owns
    CARS ||--o{ CONVERSATIONS : discusses
    CONVERSATIONS ||--o{ MESSAGES : contains
    CONVERSATIONS ||--o| DIAGNOSIS_RESULTS : concludes
    USERS ||--o{ LLM_CALLS : generates
```

| Entity | Important fields and purpose |
|---|---|
| `users` | UUID identity, unique email, bcrypt password hash, creation time |
| `cars` | Owner, make/model/year/mileage; year and nonnegative-mileage checks |
| `documents` | Owner/car, server-generated S3 key, filename, ingestion status/job/error |
| `conversations` | Owner/car, active/complete/closed status, static prompt version/hash |
| `messages` | Append-only user/assistant text and timestamp; Stage 4 adds image S3 key and nullable structured image extraction on user messages |
| `diagnosis_results` | One final structured result per conversation, citations, origin, review state/reasons, and judge metadata; Stage 4 adds `ok|flagged|blocked` status and safety-filter matches |
| `llm_calls` | Append-only node/model/prompt identity, token counts, integer minor-unit cost, currency, latency, status; user reference becomes null if the user is deleted |

Conversation message text is the durable chat transcript. Internal model/tool
transcripts are not persisted: they are rebuilt from stored user/assistant
messages on each turn. The model's diagnosis is JSONB, while the HTTP response
uses snake_case JSON. Money values use integer minor units and an explicit
currency, never floating point.

Foreign keys cascade cars/documents/conversations/messages/results with their
owners/parents where appropriate. LLM-call rows survive account deletion with
`user_id = NULL` for operational history.

## 7. Manual upload and retrieval architecture

```mermaid
sequenceDiagram
    participant D as Driver
    participant A as FastAPI
    participant P as PostgreSQL
    participant S as S3
    participant K as Bedrock Knowledge Base

    D->>A: POST PDF to owned car
    A->>A: Check content type, PDF magic, size, first-page text, per-car limit
    A->>P: Insert pending document with server-generated UUID key
    A->>S: Put manuals/{user}/{car}/{document}.pdf
    A->>S: Put matching .metadata.json sidecar
    A->>K: Start ingestion job for configured data source
    K-->>A: Job ID or conflict (already running)
    A->>P: Save job ID (null when another job is running)
    A-->>D: 201 document status
    D->>A: Poll document status
    A->>K: Query document status / ingestion job
    A->>P: Persist refreshed status
    A-->>D: pending, ready, or failed
```

PDF validation happens before S3 writes: the request must be `application/pdf`,
start with `%PDF-`, be no larger than 25 MB, and contain at least 200 stripped
text characters in the first five pages. Scanned PDFs are rejected; OCR is not
included. Each car is capped at three documents.

The S3 key layout is
`manuals/{user_id}/{car_id}/{document_id}.pdf`, with a server-written metadata
sidecar carrying `car_id`, `user_id`, and `document_id`. The client cannot
choose those values. The Bedrock data source ingests only `manuals/`, so later
chat images under `images/` are not indexed as manual content.

At query time, the retrieval service first confirms ready manual rows for the
owned `user_id` and `car_id`. It then calls Bedrock `Retrieve` with a
server-supplied `car_id` equality filter, asks for ten candidates, applies the
configured minimum score, sorts by relevance, and returns at most five chunks.
Chunk IDs are deduplicated and assigned turn-local labels (`S1`, `S2`, …); the
server retains the label-to-chunk map for citation verification and response
rendering.

### Stage 9: keeping the Knowledge Base in sync

Manuals change, and a stale or duplicated manual gives wrong or conflicting
answers. Stage 9 keeps the KB aligned with what the user actually has:

- **Content-hash dedupe.** Each upload's PDF bytes are hashed (sha256). If the
  same car already has a pending or ready document with that hash, the API
  returns it with `200` and does not upload or re-ingest anything.
- **Replace, don't pile up.** `PUT /api/cars/{car_id}/documents/{document_id}`
  uploads a new version of a ready manual. The old row becomes `superseded`
  (with `superseded_at`), its PDF and `.metadata.json` are deleted from S3, and
  ONE ingestion job is started: the S3 data-source sync both embeds the new file
  and removes the deleted file's vectors. A pending manual cannot be replaced
  (409) so two versions never race; a failed one is simply superseded.
- **Only current manuals are retrievable.** Retrieval filters on `car_id` AND
  `document_id IN (ready documents)`. A superseded manual can therefore never be
  cited, even in the window before the sync removes its vectors. While the new
  version is still pending, the car has no ready manual and the agent uses the
  no-manual path rather than answering from the version the user replaced.
- **Reconciliation.** With `RECONCILE_ENABLED=true` (on in ECS) an in-process
  background task checks every pending document every
  `RECONCILE_INTERVAL_SECONDS`, marks it ready or failed, starts ingestion when
  none is running, and retries a failed ingestion exactly once
  (`ingestion_retries`). A Postgres advisory lock keeps it to one runner when
  several API tasks are up. In-process was chosen over EventBridge/Lambda
  because it reuses the existing status code and needs no new infrastructure or
  IAM; ingestion volume is tiny.
- **Backfill.** `scripts/dedupe_documents.py` (dry run by default) hashes
  pre-Stage-9 rows from S3 and supersedes duplicate ready copies.

## 8. Diagnosis workflow

### Conversation lifecycle

```mermaid
sequenceDiagram
    participant D as Driver
    participant A as Conversation API/service
    participant P as PostgreSQL
    participant G as LangGraph
    participant K as Bedrock Knowledge Base
    participant M as Claude on Bedrock

    D->>A: Create conversation for owned car
    A->>P: Save active status + diagnosis prompt version/hash
    D->>A: Submit message
    A->>P: Load owned conversation, ready manuals, and prior user/assistant history
    A->>G: Invoke graph with server-owned user/car config and current turn
    G->>M: Tool-constrained diagnosis call
    M-->>G: search_manual, ask_user, or submit_diagnosis
    opt search_manual
        G->>K: Retrieve with server car_id filter
        K-->>G: Ranked manual chunks
        G->>M: Return chunks as tool result
    end
    alt Clarification required
        G-->>A: Terminal question
        A->>P: Append user + assistant question
        A-->>D: question
    else Diagnosis completed
        G-->>A: Validated diagnosis + source map + review state
        A->>P: Append messages and diagnosis result atomically
        A-->>D: result, resolved sources, needs_review
    end
```

### LangGraph responsibilities

**LangGraph and LangChain have different jobs here.** LangGraph's `StateGraph`
owns the workflow: state updates, loops, conditional edges, and termination.
`langchain-aws` supplies the `ChatBedrockConverse` model adapter, while
`langchain-core` supplies message and tool-schema primitives. Those libraries
are complementary; this is not a LangChain agent loop hidden behind LangGraph.
All inference still goes through AWS Bedrock.

The graph keeps the model's authority deliberately narrow:

0. **`topic_check`** — A text-only classification call using
   `BEDROCK_TOPIC_MODEL_ID` (falling back to the judge model) checks the latest
   message with up to six recent
   user/assistant messages and an attachment-presence flag (never photo pixels).
   It asks for JSON text, then validates it as `TopicVerdict`, so models without
   structured-output or tool-call support can still be used.
   Car faults, warning lights, owner-manual questions, and relevant short replies
   proceed. Off-topic content ends the graph with a fixed 422 redirect; classifier
   failure ends it with a retryable 503. Neither persists a chat turn, consumes
   an image slot, nor invokes the downstream nodes. Any pre-uploaded image is
   cleaned up. This check does not replace citation or safety validation.
0b. **`summarise_history`** — Bounds the agent's context. The last
   `HISTORY_KEEP_TURNS` user/assistant pairs plus the current message stay
   verbatim; older messages are folded into one short summary produced by a
   cheap model (`BEDROCK_SUMMARY_MODEL_ID`, falling back to the topic, then
   judge, model) with the versioned `history_summary_v1.md` prompt. The summary
   and the number of messages it covers are stored on the conversation and
   replayed on later turns, so only newly aged turns are summarised. The
   summary is appended to the rendered diagnosis prompt (the static template
   hash is unchanged) and the summarised messages are removed from the
   state. Older text no longer than the summary cap is kept verbatim without a
   call, because compression cannot lower that bound. Summariser failure keeps
   the full verbatim history (fail safe). Every
   turn logs a `context_budget` JSON event with estimated input tokens before
   and after; actual usage is in the `agent` rows of `llm_calls`.
1. **`extract_image`** — Calls the vision model only when the current message
   has a processed image. The diagnosis model receives the resulting text
   extraction, not raw pixels. Earlier extraction context is reused without
   another vision call.
2. **`agent`** — `ChatBedrockConverse` gets the versioned diagnosis prompt and
   binds three tool schemas. Tool choice is `any`, so each model turn must use a
   tool. The server forces `submit_diagnosis` on the last allowed graph call
   and on the sixth user turn.
3. **`tools`** — `search_manual` uses only `config["configurable"]` for owner
   and car identifiers. It retrieves ten candidates from the Knowledge Base;
   with `RERANK_ENABLED` it reorders them with Bedrock Rerank (Cohere Rerank
   3.5 by default, optionally in `RERANK_REGION`) and keeps four, otherwise it
   keeps the top five by vector score. Any rerank error falls back to
   retrieval order and is logged as a failed `rerank` row in `llm_calls`.
   `ask_user` and `submit_diagnosis` are terminal. Every
   tool-use block receives a corresponding tool result, including errors.
4. **`validate`** — The submitted diagnosis is parsed as `DiagnosisResult`.
   Invalid structured output receives one correction attempt, then the turn
   fails without persisting user-facing messages.
5. **Citation verification (`citations` node)** — remove unverified source IDs, clamp confidence
   and add a fixed missing-information explanation when no verified source
   remains.
6. **`safety_filter`** — a deterministic, one-directional keyword
   check can escalate a result to the complete professional-only safety shape.
7. **`safety_judge`** — an independent structured-output model sees only
   user messages, image extractions, and the post-filter result—not the agent
   transcript. Timeout/failure flags the result; block findings suppress the
   result body and return a server-authored fallback.
8. **`review_flags`** — collect stable, deduplicated reasons such as
   low confidence, no retrieved chunks, forced completion, fabricated
   citations, image issues, safety escalation, or judge unavailability.

`search_manual(query)` is the only retrieval tool. `ask_user(question)` ends
with one clarifying question. `submit_diagnosis(result)` ends with the Pydantic
diagnosis schema. Neither tool can accept the authenticated user ID or car ID
as a model-visible parameter.

### Result contract and provenance

The diagnosis includes a summary, one to three likely causes, confidence from
0–100, safety fields, next step, optional integer-minor-unit DIY cost, source
IDs, missing information, and explanatory text. Cross-field validators enforce
the safety-critical result shape and prevent an ungrounded result from claiming
confidence above 60.

Only retrieved source IDs can be cited. The response and stored result resolve
valid IDs to a filename, optional page, and short excerpt. If no manual chunk
was retrieved, `no_sources` is recorded and the model must explain what is
unknown. A prompt version and SHA-256 of its static template are attached to
each conversation and every model call.

## 9. Stage 4 image and safety design

### Image ingress and privacy boundary

The message endpoint accepts multipart text plus an optional JPEG, PNG, or
WEBP. The server checks magic bytes and a 5 MB cap, verifies the image with
Pillow while retaining its decompression-bomb pixel limit, applies EXIF
orientation, resizes the longest side to at most 1568 pixels, and re-encodes
JPEG at quality 85 without EXIF. The S3 key is generated by the server under
`images/{user_id}/{conversation_id}/{uuid}.jpg`; no caller chooses the owner,
conversation, or key.

At most three image-bearing user messages are accepted per conversation. The
service locks the owned conversation row during a turn, then reloads it and
counts persisted photos. Concurrent requests therefore cannot both claim the
last available image slot or bypass the conversation's terminal state. The
processed bytes are passed to the current graph invocation as transient
`image_bytes`; they are not saved in graph checkpoints or PostgreSQL. Only the
S3 key and the validated structured extraction are stored on the user message.
Earlier extractions are reused as labeled text and earlier image bytes are not
downloaded or sent again. Image-quality review reasons also carry into the
follow-up diagnosis. An uploaded object is removed best-effort if its turn fails
before persistence; cleanup failures are logged.

For example, the request contract is:

```bash
curl -H "Authorization: Bearer $TOKEN" \
  -F 'content=What does this dashboard warning mean?' \
  -F 'image=@dashboard.jpg' \
  "http://localhost:8000/conversations/$CONVERSATION_ID/messages"
```

Omit the `image` field for a text-only turn. The server does not trust the
filename, declared MIME type, or a client-supplied S3 key.

### Vision, citations, and safety ordering

The extractor uses the agent's Bedrock model with
`ImageExtraction` structured output and a dedicated immutable prompt. It
reports visible facts only. It has a 30-second timeout and one retry. If both
attempts fail, the agent receives a fixed “photo could not be analysed” note
and `image_unreadable` is added. Unrelated or low-quality/low-confidence
photos also add review reasons.

After diagnosis validation, the graph checks citations before safety logic.
Then deterministic keyword matches inspect all conversation user text, current
and stored image extractions, and the result. Matches may only escalate;
they never downgrade. The safety judge is a separate Bedrock call with its own
versioned prompt and a 20-second timeout plus one retry. Its output can cause
urgent advice, a fixed do-not-drive banner, or a blocked response. A blocking
result is retained in the database with `status="blocked"` for review, but its
diagnosis body is not returned by the turn or later conversation reads.
Only the fixed fallback is saved as the assistant's chat text in that case,
so replaying history cannot re-expose the withheld diagnosis.

| Turn outcome | User-visible data | Persisted diagnosis status |
|---|---|---|
| Clarifying question | `type=question`, question, optional extraction | No diagnosis yet; conversation stays active |
| Valid result without review reasons | `type=result`, structured result and resolved sources | `ok` |
| Valid result requiring review | Result plus `needs_review=true` and ordered reasons | `flagged` |
| Blocked result | `type=blocked`, fixed fallback, review reasons; no diagnosis body or sources | `blocked` (withheld result retained internally) |

`needs_review` is an indicator, not proof that a human has reviewed a result.
There is deliberately no review-queue UI in this project.

The rule-based filter deliberately accepts false positives: for example, a
phrase such as “the brakes are fine” may still match the brake keyword and
require review. This asymmetric behavior favors escalation over a missed
hazard. The judge cannot reverse deterministic safety escalation.

## 10. Failure handling and observability

Domain errors from the send-message route share one JSON shape,
`{"detail": str, "code": str, "retryable": bool}`, so the frontend switches on
`code` instead of status or message text. Codes are defined in
`backend/app/core/errors.py` (`ErrorCode`): `off_topic`,
`topic_check_unavailable`, `diagnosis_failed`, `diagnosis_timeout`,
`diagnosis_unavailable`, `conversation_not_active`, `turn_limit_reached`,
`image_limit_reached`, `image_too_large`, `image_invalid`, and
`image_storage_unavailable`. FastAPI request-validation 422s keep their
list-shaped `detail` and have no `code`.

| Failure | Expected handling |
|---|---|
| Invalid/oversized manual or image | 422/413 before any S3 or Bedrock call |
| Per-car document or per-conversation image limit reached | 409 |
| User does not own car/conversation | 404 |
| Off-topic user message | Fixed 422 redirect; no persisted turn or downstream model/tool calls |
| Topic checker timeout/invalid output twice | Retryable 503; conversation remains active |
| Bedrock ingestion already running | Keep document pending with no job ID; polling can retry |
| S3/Bedrock client failure | Log internal details; return a generic 502 or fail closed for the judge |
| Diagnosis timeout | 504; do not persist a half turn |
| Invalid diagnosis output or clarifying question (e.g. over-long `ask_user`) | One bounded repair attempt; then retryable 503 (`diagnosis_failed`) and no conversation message persistence |
| Image extraction timeout/invalid output twice | Continue with no extraction, `image_unreadable`, and a fixed context note |
| Safety judge timeout/invalid output twice | Return the result flagged with `judge_unavailable` |
| LLM telemetry insert failure | Log it; do not break the user request |
| Blocking safety finding | Return only the constant fallback; persist the withheld result as blocked |

The whole graph has a server-defined ceiling in
`GRAPH_TIMEOUT_SECONDS`, in addition to bounded image and judge retries. The
per-call timeouts do not permit an unbounded workflow.
The topic checker has a twelve-second timeout per attempt and one retry, inside
the same graph deadline.
The topic checker has an eight-second timeout per attempt and one retry, inside
the same graph deadline. It uses `topic_check_v1.md`; every attempt records the
static template hash, model identity, usage, latency, and status in `llm_calls`.

The `llm_calls` table records node, model, prompt version/hash, token counts,
latency, status, and cost in integer minor units when available. Model calls
log in `finally`; telemetry writes are best-effort and isolated from the
conversation transaction.

LangSmith tracing complements `llm_calls` with full run trees (graph nodes,
tool calls, and each Bedrock call). The LangChain/LangGraph runtime reads
`LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT`, and
`LANGSMITH_ENDPOINT` from the environment; pytest forces it off, and
production enables it through the Terraform `langsmith_tracing` variable
(default on) with only the secret field name in Terraform. `run_turn` sets the
root run id to the HTTP `request_id` and attaches identifiers only
(`conversation_id`, `prompt_version`, `prompt_hash`, `user_turn`,
`request_id`; LangGraph adds `langgraph_node`), never user text. Traces still
contain user messages and photo payloads sent to the vision model, so
`llm_calls` remains the system of record and LangSmith is a debugging aid.

Application logs are JSON lines (`app/core/logging.py`): a request-scoped
`ContextVar` holds the server-generated `request_id`, a `LogRecord` factory
stamps it on every record, and `log_event` emits typed events
(`http_request`, `context_budget`, `rerank`) as top-level fields. The same id
is returned as `X-Request-ID`, so a CloudWatch Logs Insights filter and a
LangSmith trace resolve to the same turn.

Operational metrics are PostgreSQL views (`metrics_daily_cost`,
`metrics_node_latency`, `metrics_review_rates`) created by migration over
`llm_calls`, `diagnosis_results`, and a seeded `llm_prices` table of list
prices in integer minor units; cost is computed at query time so per-row
rounding never accumulates. They are read with `psql`; there is no admin API.

## 11. Configuration and infrastructure

Configuration is read through `pydantic-settings`; secrets are not committed.
Local AWS access uses the developer's AWS profile mounted read-only into the API
container, never AWS keys in `.env`.

Terraform is written incrementally and **must not be applied until explicitly
authorized**. Stages 1–3 define the uploads bucket, budget, S3 Vectors/Knowledge
Base, and a standalone least-privilege app policy. The policy scopes model
invocation to configured profiles/models, Knowledge Base actions to the
project's KB, and object access to `manuals/*` and `images/*`. Future stages
add CloudFront, EC2/SSM, Secrets Manager containers, and CloudWatch logs.

Expected deployment is a Docker Compose stack on EC2 with PostgreSQL, a
CloudFront-served frontend, and `/api/*` routed to the API. Secrets are
populated outside Terraform state; S3 is private and encrypted; instance
administration uses SSM rather than SSH. Deployment remains a later stage.

## 12. Test strategy and current verification limits

- **Unit tests** validate JWT, schemas/invariants, file validation, prompt
  contracts, retrieval/tool routing, image preprocessing, citation filtering,
  safety escalation, and model-call logging without real AWS calls.
- **API tests** exercise authenticated routes, cross-user 404s, turn
  persistence, failure non-persistence, and image/message limits using
  in-memory SQLite and fake graph/AWS wrappers.
- **Migration checks** passed both offline PostgreSQL DDL rendering and applying
  the complete migration chain to a fresh PostgreSQL 16 container. Alembic
  reported no model/schema drift.
- **Runtime checks** passed an API container build and HTTP health/auth/car/
  conversation/file-validation probes. A live-PostgreSQL concurrency check
  accepted exactly three simultaneous photo turns and rejected the fourth.
  That check used fake model/storage wrappers, not AWS.
- **AWS manual checks** require the development Knowledge Base, S3 bucket,
  model access, and real inference profile IDs. Their results belong in
  [stage2_notes.md](./stage2_notes.md) and
  [stage3_notes.md](./stage3_notes.md) and
  [stage4_notes.md](./stage4_notes.md). Live AWS Stage 4 checks remain pending;
  passing fake-model tests does not establish real model quality or latency.

The architecture intentionally excludes streaming/SSE, OCR for scanned
manuals, vector extensions in PostgreSQL, LangGraph checkpointers, refresh
tokens, password reset, quotas, payments, and a review-queue UI.

## 13. Evaluation boundary

The opt-in [`evals/`](../evals/) package imports the application, never the
other way around. Its fixture script either uploads an owner manual to a
dedicated evaluation user and car through the existing services, or reuses an
already-owned manual car without changing its S3 metadata. A separate matching
car has no documents.

The diagnosis suite creates a fresh conversation per case and calls the same
`run_turn` service as the API. Multi-turn cases proceed only while the prior
turn asked a question. The judge suite calls the independent safety judge
directly with hand-written, schema-validated results. The runner collects
per-node telemetry while still writing `llm_calls`, checks explicit
expectations, and records JSON plus Markdown summaries. Blocked diagnosis text
and manual excerpts are not copied into run artifacts.

`DIAGNOSIS_PROMPT_VERSION` selects the default template. The selected version
and static-template hash are pinned on conversation creation and checked on
later turns; the runner may select a different version per run. Evaluation
calls are never made by pytest or CI and require an explicit confirmation
unless `--yes` is given. Page ground truth, photos, AWS resources, and live
v1/v2 results are currently pending; see [RESULTS.md](../evals/RESULTS.md).
