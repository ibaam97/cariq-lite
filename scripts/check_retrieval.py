"""Diagnose the eval "retrieval hit rate 0/3": are the target phrases in the KB,
and does the app's retrieval return and attribute them?

For each graph eval case with `retrieval_text_any_of`, this calls Bedrock
Retrieve with the SAME filter the app uses (car_id AND ready document_ids) and
reports, without printing manual text beyond a short window around a match:

  * whether any returned chunk contains a target phrase (case/space-insensitive)
  * top scores and chunk lengths
  * whether each chunk could be attributed to a ready document (the eval metric
    only counts attributed chunks)
  * the KB data source's chunking configuration

    cd backend && uv run python ../scripts/check_retrieval.py
    cd backend && uv run python ../scripts/check_retrieval.py --query "battery light"

Read-only: it never writes to the database, S3 or the KB.
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

from app.agent import retrieval  # noqa: E402
from app.core.aws import aws_session  # noqa: E402
from app.core.config import get_settings  # noqa: E402

WINDOW = 40


def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


def _snippet(text: str, target: str) -> str:
    flat = _norm(text)
    at = flat.find(target)
    if at < 0:
        return ""
    start, end = max(0, at - WINDOW), at + len(target) + WINDOW
    return f"…{flat[start:end]}…"


def _cases() -> list[dict]:
    path = ROOT / "evals" / "cases" / "diagnosis.jsonl"
    return [
        case
        for case in (json.loads(line) for line in path.read_text().splitlines() if line.strip())
        if case.get("retrieval_text_any_of")
    ]


async def _check(query: str, targets: list[str], car_id: UUID, user_id: UUID) -> None:
    settings = get_settings()
    documents = await retrieval._ready_documents(user_id, car_id)
    print(f"  ready documents for car: {len(documents)} {[d.filename for d in documents]}")
    if not documents:
        print("  -> no ready manual: retrieval is skipped entirely (no-manual path).")
        return
    lookup = {f"s3://{settings.s3_uploads_bucket}/{d.s3_key}": d for d in documents}
    lookup.update({f"document_id:{d.id}": d for d in documents})
    client = aws_session.client("bedrock-agent-runtime")
    response = client.retrieve(
        knowledgeBaseId=settings.kb_id,
        retrievalQuery={"text": query},
        retrievalConfiguration={
            f"{settings.kb_search_type}SearchConfiguration": {
                "numberOfResults": retrieval.RETRIEVE_RESULTS,
                "filter": {
                    "andAll": [
                        {"equals": {"key": "car_id", "value": str(car_id)}},
                        {"in": {"key": "document_id", "value": [str(d.id) for d in documents]}},
                    ]
                },
            }
        },
    )
    results = response.get("retrievalResults", [])
    print(f"  returned chunks: {len(results)} (min_score filter in app: {settings.retrieval_min_score})")
    normalized_targets = [_norm(t) for t in targets]
    any_hit = False
    for index, result in enumerate(results, start=1):
        chunk = retrieval._make_chunk(result, lookup)
        hits = [t for t in normalized_targets if t in _norm(chunk.text)]
        any_hit = any_hit or bool(hits and chunk.document_id)
        below = " (below min_score, dropped by app)" if chunk.score < settings.retrieval_min_score else ""
        print(
            f"  #{index} score={chunk.score:.3f}{below} len={len(chunk.text)} "
            f"page={chunk.page} attributed={'yes' if chunk.document_id else 'NO'} "
            f"hit={hits or '-'}"
        )
        for target in hits:
            print(f"      {_snippet(chunk.text, target)}")
    print(f"  => eval would count a hit: {any_hit}")


def _print_chunking() -> None:
    settings = get_settings()
    if not settings.kb_data_source_id:
        return
    client = aws_session.client("bedrock-agent")
    data_source = client.get_data_source(
        knowledgeBaseId=settings.kb_id, dataSourceId=settings.kb_data_source_id
    )["dataSource"]
    ingestion = data_source.get("vectorIngestionConfiguration", {})
    print("Data source chunking:", json.dumps(ingestion.get("chunkingConfiguration", "default"), default=str))


async def main() -> None:
    parser = argparse.ArgumentParser(description="Check eval retrieval targets against the KB.")
    parser.add_argument("--fixtures", type=Path, default=ROOT / "evals" / "fixtures.json")
    parser.add_argument("--query", help="Ad-hoc query instead of the eval cases.")
    args = parser.parse_args()

    fixtures = json.loads(args.fixtures.read_text())
    user_id = UUID(fixtures["user_id"])
    car_id = UUID(fixtures["cars"]["manual"])
    _print_chunking()

    if args.query:
        print(f"\nquery: {args.query!r}")
        await _check(args.query, [], car_id, user_id)
        return
    for case in _cases():
        query = case["turns"][0]["content"]
        print(f"\n{case['id']}: query={query!r} targets={case['retrieval_text_any_of']}")
        await _check(query, case["retrieval_text_any_of"], car_id, user_id)
    print(
        "\nNote: the agent writes its own search_manual queries, which may differ from the"
        " user's words. A phrase found here but missed in evals points at query wording;"
        " a phrase found nowhere points at the target text or chunking."
    )


if __name__ == "__main__":
    asyncio.run(main())
