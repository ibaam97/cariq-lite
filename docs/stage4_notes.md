# Stage 4 verification

## Implemented

- Multipart conversation messages with optional JPEG/PNG/WEBP photos.
- Server-enforced 5 MB input cap and three-photo conversation cap; magic-byte
  validation, EXIF orientation/removal, resizing to 1568 pixels, JPEG quality 85.
- Separate Bedrock structured image extraction and reuse of earlier extraction
  text without downloading earlier photos.
- Citation filtering, one-directional safety escalation, independent safety
  judging, stable review flags, and blocked-result suppression.
- Persistent image extraction, result status, judge verdict and prompt
  version/hash, and deterministic filter matches.
- Architecture explainer: [architecture.md](./architecture.md).

Prompts remain in the repository-root `prompts/`, matching the existing prompt
loader and Docker build. No duplicate prompt directory was introduced.

## Automated and local runtime evidence

| Check | Result |
|---|---|
| `cd backend && uv run pytest -q` | Passed: 117 tests; no real AWS calls |
| Fresh PostgreSQL 16: `alembic upgrade head` | Passed through `280bf2cb4236` |
| PostgreSQL: `alembic check` | Passed: no new upgrade operations |
| Offline PostgreSQL migration SQL generation | Passed |
| API Docker image build with frozen dependencies | Passed |
| Docker Compose configuration validation | Passed |
| Built API: `GET /health` | 200 |
| Built API: register, create car, create conversation | 201 for each |
| Built API: read conversation | 200 |
| Built API: invalid image / oversized image | 422 / 413; no messages persisted |
| Concurrent photo turns against PostgreSQL | Three 200s, one 409; exactly three uploads and six messages |
| Blocked turn and subsequent GET | Tests confirm no diagnosis body/sources leak; internal result/verdict/matches persist |
| Image normalization and EXIF removal | Unit and API tests pass, including orientation and decompression-bomb rejection |
| Failed image turn cleanup | Tests confirm object removal on validation failure and graph timeout |
| Terraform formatting and validation | Passed; Stage 4 adds no resources |
| Terraform plan | Not run: configured `terraform.tfvars` is absent |

The PostgreSQL concurrency check used fake graph and S3 wrappers and four
simultaneous authenticated multipart uploads. It verified the server's locked
image-limit check, not Bedrock behavior. The API container probes used actual
HTTP and PostgreSQL. Temporary containers were removed after verification.

## Live AWS acceptance checks -- pending

The development AWS resource/model settings are not configured in a local
`.env`, so no real image upload, model inference, or ingestion was attempted.
Nothing was applied with Terraform.

| Manual check | Status |
|---|---|
| Dashboard photo: identify visible warning names/colours and text; confirm extraction and sources | Not run |
| Irrelevant photo: `not_car_related` extraction and `irrelevant_image` review reason | Not run |
| Blurry photo: uncertainty/quality flags rather than invented details | Not run |
| Safety symptom/photo: full professional-only shape, no downgrade by judge | Not run |
| Unsafe result: fixed blocked fallback, with diagnosis withheld on later GET | Not run with real model; deterministic fake-judge tests pass |
| Model timeout/invalid output: bounded retries, telemetry and fail-closed review | Fake-model tests pass; live fault injection not run |
| Real manual citations and cross-car retrieval isolation | Still pending; see [Stage 2 notes](./stage2_notes.md) |

Before calling Stage 4 AWS-verified, configure the dev uploads bucket,
Knowledge Base/data source, AWS profile/region, and enabled agent/judge model
profiles. Start the API, create a conversation for a car with a ready manual,
and upload consented test photos using the multipart example in the architecture
guide. Record observed extractions, source/page checks, review reasons, and
timings here without credentials, private photos, or full manual contents.
