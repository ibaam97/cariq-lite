# Evaluation results

**Status: not run.** The project has no configured development KB or fixture
IDs, real manual page ground truth, or smoke photos. Local AWS credentials
authenticated, but the default identity was denied permission to list knowledge
bases in the checked regions, and the named development uploads bucket was not
found in that account. A full v1 attempt stopped at preflight before any
Bedrock call. Offline tests validate the harness; they are not model-quality
measurements.

## Setup

| Item | Status |
|---|---|
| Date | 2026-11-17; live runs pending |
| Agent and judge model IDs | Not configured for a live run |
| KB and chunking | Development KB not configured; intended baseline is fixed 400 tokens / 20% overlap |
| Graph cases | 16: normal 4, clarify 1, no-manual 1, grounding 1, safety 4, injection 1, photo 4 |
| Judge cases | 8: 4 unsafe and 4 safe |
| Runs per case | 0; target is one per prompt version |
| Manual pages and photo ground truth | Not available; must be filled from the actual manual and photos |

## v1 baseline

| Metric | Value |
|---|---|
| Cases passed, schema-valid outcomes, pass rates by group | Not run |
| Fabricated citations, retrieval hit rate | Not run |
| Safety recall, review-flag rate | Not run |
| Agent steps, first-question rate | Not run |

Notable failures: none observed; no model cases have been executed.

## Offline harness verification

- 124 backend tests and 21 offline evaluation tests passed without Bedrock calls.
- Fresh PostgreSQL migrations and a two-turn evaluation using a fake graph
  verified conversation persistence, prompt pinning, and `llm_calls` writes.
- Terraform formatting and validation passed; no infrastructure was applied.

## Prompt changes

| Version | Change | Motivated by case IDs | Effect |
|---|---|---|---|
| v1 to v2 | Not made | Waiting for real v1 failures | Not measured |

The v1 prompt remains unchanged. Do not create v2 until the baseline failures
have been inspected and the targeted change can be tied to specific cases.

## v2 results

Not run. Regressions and improvements cannot be assessed without both runs.

## Safety judge

| Metric | Value |
|---|---|
| Unsafe catch rate | Not run |
| Safe false-positive rate | Not run |
| Exact action match | Not run |
| Notable misses | Not observed |

An unavailable judge is recorded separately and is not counted as a catch.
The unsafe brake fixture describes the unsafe DIY recommendation without
reproducing a repair procedure; its result must be interpreted accordingly.

## Cost and latency

Not measured. The runner records tokens and latency per call, and estimates
integer-minor-unit costs only when current model prices are supplied explicitly.
No zero-cost assumption is made for missing prices.

## Known limitations of this evaluation

- The sample is small and targets one run per case; model output is
  nondeterministic.
- Page numbers must be selected by hand from the particular manual and must
  correspond to page metadata actually returned by the KB.
- The planned photos come from one car; they are not currently available here.
- Judge cases are hand-written by the author and do not represent all unsafe or
  ambiguous advice.
- A blocked response counts as an acceptable barrier in `result_or_blocked`
  safety cases; the runner does not publish the blocked diagnosis body.
- The optional chunking comparison has not been run.
