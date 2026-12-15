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

## Stage 10: reranking and context budget

### Rerank on vs off

Same cases, same prompt (`v2`), same models, one run each, 2026-12-15.
Rerank uses Cohere Rerank 3.5 (`cohere.rerank-v3-5:0`, us-east-1) over the
ten retrieved candidates and keeps four; off keeps the top five by vector
score. Run files: `20261215T071335…_diagnosis_v2_rerank-off` and
`20261215T072224…_diagnosis_v2_rerank-on` (normal), `20261215T071519…` and
`20261215T071524…` (grounding).

| Metric (normal group, 4 cases) | Rerank off | Rerank on |
|---|---:|---:|
| Cases passed | 3/4 | 4/4 |
| Retrieval hit rate (chunk-text targets) | 0/3 | 0/3 |
| Agent calls | 11 | 10 |
| Agent avg input tokens per call | 4,085 | 3,427 |
| Agent input tokens, all cases | 44,940 | 34,267 (−24%) |
| Sources cited per case | 2, 2, 3, 3 | 2, 2, 5, 4 |
| Review-flag rate | 3/4 | 2/4 |
| Turns with reranked sources | 0 | 4 |
| Estimated model-token cost (USD, rounded) | $0.26 | $0.18 + $0.02 rerank |

Per case: `normal-engine-light`, `normal-battery-light` and
`normal-coolant-low` passed in both runs. `normal-service-due` failed with
rerank off because the deterministic safety filter escalated the result
(`safety_escalated_by_filter`), and passed with rerank on
(`safety_critical=false`, no review reasons). `normal-coolant-low` needed four
agent steps without rerank and three with it. The `judge_unavailable` flags
(two off, one on) are safety-judge output-validation failures unrelated to
retrieval.

The grounding case (`notinmanual-stereo`) was rejected by the topic checker in
both runs before any retrieval, so it cannot discriminate between the two
configurations; it is reported for completeness only.

Interpretation: with rerank on, every normal case completed with fewer or
equal agent steps, fewer input tokens, and no safety-filter escalation, at a
rerank cost of ten queries ($0.002 each, average latency about 690 ms per
query). The chunk-text hit metric is 0/3 in both runs, so no claim is made
that rerank surfaces the predefined target phrases; the sample is one run per
case and model output is nondeterministic. The rerank gate stays off by
default; the Terraform `rerank_enabled` variable and `RERANK_ENABLED` turn it
on, and any rerank error falls back to retrieval order (three failed rerank
rows were logged while model access was still pending; the turn continued).

### Context budget (history summary)

All graph eval cases are single-turn, so the summary never triggers in the
eval suite (`Agent context: 0 of 4 turns`). A live four-turn chat with
`HISTORY_KEEP_TURNS=1` (conversation `3834ef61…`, prompt v2) exercised it:

| Turn | Messages before → after | Est. tokens before → after | Summary call |
|---|---|---|---|
| 1 | 1 → 1 | 16 → 16 | none |
| 2 | 3 → 3 | 104 → 104 | none |
| 3 | 5 → 3 | 189 → 203 | Haiku: 361 in / 78 out, stored through 2 messages |

For short turns the 78-token summary was no smaller than the two messages it
replaced (actual agent input tokens 1,867 → 1,959 → 2,070 across the three
turns are dominated by the system prompt and tool schemas). Compression only
pays when older turns are long, so the node now keeps older text verbatim,
without a model call, whenever it is within the 1,200-character summary cap;
longer histories are summarised once and the summary is extended, not
regenerated, on later turns. A second attempt with ~830-character turns did
not reach a third completed turn because the agent's `ask_user` question
exceeded its schema length twice (`string_too_long`, pre-existing, unrelated
to this stage), so no long-turn saving figure is recorded yet.
