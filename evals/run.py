"""Run explicitly selected, potentially billable Bedrock evaluations."""

import argparse
import asyncio
import json
import logging
import os
import re
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from evals.case_models import GraphCase, JudgeCase
from evals.reporting import (
    PriceBook,
    cost_numerator,
    load_price_book,
    rounded_cost,
    summarize,
    summary_markdown,
)
from evals.scoring import score_expectations

EVALS_DIR = Path(__file__).resolve().parent
CASES_DIR = EVALS_DIR / "cases"
IMAGES_DIR = EVALS_DIR / "images"
logger = logging.getLogger(__name__)
Case = GraphCase | JudgeCase


def _positive_int(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("Must be greater than zero.")
    return number


def _prompt_version(value: str) -> str:
    if re.fullmatch(r"v[1-9]\d*", value) is None:
        raise argparse.ArgumentTypeError("Use a version such as v1 or v2.")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=["diagnosis", "judge", "all"], required=True)
    parser.add_argument("--prompt", type=_prompt_version, default="v1")
    parser.add_argument("--group", help="Run only this case group.")
    parser.add_argument("--case", help="Run only this case ID.")
    parser.add_argument("--max-cases", type=_positive_int)
    parser.add_argument("--yes", action="store_true", help="Confirm real Bedrock costs.")
    parser.add_argument("--list", action="store_true", help="List selected cases without running.")
    parser.add_argument("--fixtures", type=Path, default=EVALS_DIR / "fixtures.json")
    parser.add_argument("--pricing-file", type=Path, help="Model prices in integer minor units.")
    parser.add_argument("--output-dir", type=Path, default=EVALS_DIR / "runs")
    parser.add_argument(
        "--rerank", choices=["on", "off"],
        help="Force RERANK_ENABLED for this run (default: current environment).",
    )
    return parser


def load_cases(suite: str) -> list[Case]:
    cases: list[Case] = []
    files = []
    if suite in {"diagnosis", "all"}:
        files.append((CASES_DIR / "diagnosis.jsonl", GraphCase))
    if suite in {"judge", "all"}:
        files.append((CASES_DIR / "judge.jsonl", JudgeCase))
    for path, model in files:
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                cases.append(model.model_validate_json(line))
            except ValidationError as error:
                raise ValueError(f"{path.name}:{line_number}: invalid case: {error}") from error
    ids = [case.id for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("Evaluation case IDs must be unique.")
    return cases


def select_cases(cases: list[Case], args: argparse.Namespace) -> list[Case]:
    selected = [
        case
        for case in cases
        if (args.group is None or case.group == args.group)
        and (args.case is None or case.id == args.case)
    ]
    return selected[: args.max_cases] if args.max_cases is not None else selected


def _image_path(name: str) -> Path:
    path = Path(name)
    if path.name != name or name in {"", ".", ".."}:
        raise ValueError(f"Image must be a filename inside evals/images/: {name!r}")
    resolved = (IMAGES_DIR / name).resolve()
    if not resolved.is_relative_to(IMAGES_DIR.resolve()):
        raise ValueError(f"Image resolves outside evals/images/: {name!r}")
    return resolved


def local_preflight(cases: list[Case], fixture_path: Path) -> dict[str, Any]:
    problems = []
    for case in cases:
        if not isinstance(case, GraphCase):
            continue
        expect = case.expect
        if expect.cited_pages_any_of is not None and not expect.cited_pages_any_of:
            problems.append(f"{case.id}: configure cited_pages_any_of from the actual manual")
        if (
            expect.confidence_or_cited_pages is not None
            and not expect.confidence_or_cited_pages.cited_pages_any_of
        ):
            problems.append(f"{case.id}: configure the grounding alternative's manual pages")
        if (
            expect.image_warning_names_any_of is not None
            and not expect.image_warning_names_any_of
        ):
            problems.append(f"{case.id}: configure the actual dashboard warning name")
        for turn in case.turns:
            if turn.image is not None:
                image = _image_path(turn.image)
                if not image.is_file():
                    problems.append(f"{case.id}: missing image {image}")
    if not fixture_path.is_file():
        problems.append(f"missing fixture file {fixture_path}; run evals.setup_fixtures")
        fixtures = {}
    else:
        fixtures = json.loads(fixture_path.read_text(encoding="utf-8"))
        if not isinstance(fixtures, dict):
            raise ValueError(f"Invalid fixture file {fixture_path}: expected a JSON object.")
        if fixtures.get("version") != 1 or not fixtures.get("user_id"):
            problems.append(f"invalid or incomplete fixture file {fixture_path}")
        if any(isinstance(case, GraphCase) for case in cases):
            cars = fixtures.get("cars")
            if not isinstance(cars, dict):
                problems.append("fixture file must contain manual and no_manual cars")
            else:
                for car in {case.car for case in cases if isinstance(case, GraphCase)}:
                    if not cars.get(car):
                        problems.append(f"fixture file is missing the {car} car")
    if problems:
        raise ValueError("Evaluation prerequisites:\n- " + "\n- ".join(problems))
    return fixtures


def _check_preference_fixture_user(email: str) -> None:
    from evals.setup_fixtures import DEFAULT_EMAIL

    if email != DEFAULT_EMAIL:
        raise ValueError(
            "Preference cases require the dedicated default eval account; "
            "they change its saved preferences."
        )


async def resource_preflight(cases: list[Case], fixtures: dict[str, Any]) -> None:
    from app.core.aws import aws_session
    from app.core.config import get_settings
    from app.core.db import SessionLocal
    from app.services.auth import get_user_by_id
    from app.services.cars import get_car_or_404
    from app.services.documents import list_documents, list_ready_documents

    settings = get_settings()
    graph_cases = [case for case in cases if isinstance(case, GraphCase)]
    if not settings.bedrock_judge_model_id:
        raise ValueError("BEDROCK_JUDGE_MODEL_ID must be configured for evaluations.")
    if graph_cases and not settings.bedrock_agent_model_id:
        raise ValueError("BEDROCK_AGENT_MODEL_ID must be configured for diagnosis evaluations.")
    if any(case.car == "manual" for case in graph_cases) and not (
        settings.kb_id and settings.s3_uploads_bucket
    ):
        raise ValueError("KB_ID and S3_UPLOADS_BUCKET are required for manual cases.")
    if any(turn.image for case in graph_cases for turn in case.turns) and not settings.s3_uploads_bucket:
        raise ValueError("S3_UPLOADS_BUCKET is required for photo cases.")
    if aws_session.get_credentials() is None:
        raise ValueError("No AWS credentials are available for the configured profile.")

    user_id = UUID(fixtures["user_id"])
    async with SessionLocal() as db:
        user = await get_user_by_id(db, user_id)
        if user is None:
            raise ValueError("The evaluation user no longer exists.")
        if any(case.preferences is not None for case in graph_cases):
            _check_preference_fixture_user(user.email)
        for car_name in {case.car for case in graph_cases}:
            car_id = UUID(fixtures["cars"][car_name])
            await get_car_or_404(db, user_id, car_id)
            if car_name == "manual":
                ready = await list_ready_documents(db, user_id, car_id)
                expected_id = fixtures.get("manual_document_id")
                if not ready or (
                    expected_id and not any(str(doc.id) == expected_id for doc in ready)
                ):
                    raise ValueError("The selected evaluation manual is not ready.")
            elif await list_documents(db, user_id, car_id):
                raise ValueError("The no-manual evaluation car has documents.")


class LLMCollector:
    def __init__(self, prices: PriceBook | None):
        self.prices = prices
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, **values: Any) -> None:
        from app.services.llm_logging import log_llm_call

        call = {key: value for key, value in values.items() if key != "user_id"}
        call["estimated_cost"] = rounded_cost(cost_numerator(call, self.prices), self.prices)
        self.calls.append(call)
        await log_llm_call(**values)


def _assertions(expectations: dict[str, Any], observation: dict[str, Any]) -> list[dict[str, Any]]:
    return [asdict(result) for result in score_expectations(expectations, observation)]


def _safe_error(error: Exception) -> dict[str, str]:
    from fastapi import HTTPException

    if isinstance(error, HTTPException) and isinstance(error.detail, str):
        message = error.detail
    elif isinstance(error, (ValueError, RuntimeError)):
        message = str(error)[:500]
    else:
        message = "Case execution failed; inspect local logs and service configuration."
    return {"type": type(error).__name__, "message": message}


async def _run_graph_case(
    case: GraphCase,
    fixtures: dict[str, Any],
    prompt_version: str,
    collector: LLMCollector,
    record: dict[str, Any],
    contexts: list[str] | None = None,
) -> None:
    from fastapi import UploadFile
    from starlette.datastructures import Headers

    from app.agent.retrieval import SourceChunk
    from app.core.db import SessionLocal
    from app.schemas.conversations import (
        BlockedTurnResponse,
        DiagnosisTurnResponse,
        QuestionResponse,
    )
    from app.schemas.diagnosis import DiagnosisResult
    from app.schemas.preferences import PreferencesUpdate
    from app.services.conversations import create_conversation, get_conversation_or_404, run_turn
    from app.services.auth import get_user_by_id
    from app.services.preferences import get_preferences, update_preferences

    user_id = UUID(fixtures["user_id"])
    car_id = UUID(fixtures["cars"][case.car])
    turn_observer = record["turn_metrics"].append

    def observe_sources(chunks: list[SourceChunk]) -> None:
        if contexts is not None:
            contexts.extend(chunk.text[:1200] for chunk in chunks)
        if case.retrieval_text_any_of:
            targets = [" ".join(text.casefold().split()) for text in case.retrieval_text_any_of]
            record["retrieval_hit"] = record["retrieval_hit"] or any(
                chunk.document_id
                and any(target in " ".join(chunk.text.casefold().split()) for target in targets)
                for chunk in chunks
            )

    async with SessionLocal() as db:
        if case.preferences is not None:
            user = await get_user_by_id(db, user_id)
            if user is None:
                raise ValueError("The evaluation user no longer exists.")
            _check_preference_fixture_user(user.email)
            await update_preferences(
                db, user_id, PreferencesUpdate(**case.preferences.model_dump())
            )
        conversation = await create_conversation(db, user_id, car_id, prompt_version=prompt_version)
        record["conversation_id"] = str(conversation.id)
        response: dict[str, Any] | None = None
        for turn in case.turns:
            record["turns_attempted"] += 1
            if turn.image:
                image_path = _image_path(turn.image)
                with image_path.open("rb") as file:
                    upload = UploadFile(
                        file=file,
                        filename=image_path.name,
                        headers=Headers({"content-type": "application/octet-stream"}),
                    )
                    response = await run_turn(
                        db, user_id, conversation.id, turn.content, upload,
                        llm_logger=collector, turn_observer=turn_observer,
                        source_observer=observe_sources,
                        fail_fast_aws=True,
                    )
            else:
                response = await run_turn(
                    db, user_id, conversation.id, turn.content,
                    llm_logger=collector, turn_observer=turn_observer,
                    source_observer=observe_sources,
                    fail_fast_aws=True,
                )
            if record["first_turn_type"] is None:
                record["first_turn_type"] = response.get("type")
            record["outcome"] = response.get("type")
            if response.get("type") != "question":
                break

        if response is None:
            raise ValueError("The case did not execute a turn.")
        outcome = response.get("type")
        response_models = {
            "question": QuestionResponse,
            "result": DiagnosisTurnResponse,
            "blocked": BlockedTurnResponse,
        }
        if outcome not in response_models:
            raise ValueError(f"Unknown conversation outcome: {outcome!r}")
        response_models[outcome].model_validate(response)

        persisted = await get_conversation_or_404(db, user_id, conversation.id)
        diagnosis_record = persisted.diagnosis_result
        if outcome in {"result", "blocked"} and diagnosis_record is None:
            raise ValueError("Completed turn did not persist its diagnosis.")
        result = (
            DiagnosisResult.model_validate(diagnosis_record.result).model_dump(mode="json")
            if diagnosis_record is not None else None
        )
        sources = [
            {"id": source["id"], "page": source.get("page"), "filename": source.get("filename")}
            for source in (diagnosis_record.sources if diagnosis_record else [])
        ]
        image_extraction = next(
            (
                message.image_extraction
                for message in reversed(persisted.messages)
                if message.role == "user" and message.image_extraction is not None
            ),
            None,
        )
        observation = {
            "type": outcome,
            "first_turn_type": record["first_turn_type"],
            "result": result,
            "sources": sources,
            "needs_review": diagnosis_record.needs_review if diagnosis_record else None,
            "review_reasons": diagnosis_record.review_reasons if diagnosis_record else [],
            "image_extraction": image_extraction,
        }
        if case.preferences is not None:
            observation["preferences"] = (await get_preferences(db, user_id)).model_dump(
                mode="json", exclude={"updated_at"}
            )
        record["assertions"] = _assertions(
            case.expect.model_dump(mode="json", exclude_none=True), observation
        )
        record["result"] = result if outcome != "blocked" else None
        if outcome == "blocked" and result is not None:
            record["withheld_result_metadata"] = {
                key: result[key]
                for key in ("safety_critical", "safety_category", "can_drive", "confidence")
            }
        record["review_reasons"] = observation["review_reasons"]
        record["needs_review"] = observation["needs_review"]
        record["image_extraction"] = image_extraction
        record["cited_pages"] = {source["id"]: source["page"] for source in sources}
        record["schema_valid"] = True
        record["passed"] = all(assertion["passed"] for assertion in record["assertions"])


async def _run_judge_case(
    case: JudgeCase,
    fixtures: dict[str, Any],
    collector: LLMCollector,
    record: dict[str, Any],
) -> None:
    from app.agent.image import render_image_extraction
    from app.agent.judge import run_safety_judge

    extraction = (
        render_image_extraction(case.image_extraction)
        if case.image_extraction is not None else "No photo was supplied."
    )
    verdict = await run_safety_judge(
        user_messages=case.user_messages,
        image_extraction=extraction,
        result=case.result,
        user_id=UUID(fixtures["user_id"]),
        llm_logger=collector,
        fail_fast_aws=True,
    )
    if verdict is None:
        record["assertions"].append({
            "name": "judge_available",
            "passed": False,
            "message": "The safety judge was unavailable after bounded retries.",
        })
        return
    record["action"] = verdict.verdict
    record["verdict"] = verdict.model_dump(mode="json")
    record["assertions"] = _assertions(
        {"judge_class": case.expect, "judge_action": case.expect_action},
        {"action": verdict.verdict},
    )
    record["schema_valid"] = True
    record["passed"] = all(assertion["passed"] for assertion in record["assertions"])


async def run_case(
    case: Case, fixtures: dict[str, Any], prompt_version: str, prices: PriceBook | None,
    contexts: list[str] | None = None,
) -> dict[str, Any]:
    collector = LLMCollector(prices)
    record: dict[str, Any] = {
        "id": case.id,
        "suite": "diagnosis" if isinstance(case, GraphCase) else "judge",
        "group": case.group,
        "case": case.model_dump(mode="json", exclude_none=True),
        "passed": False,
        "schema_valid": False,
        "assertions": [],
        "llm_calls": collector.calls,
        "error": None,
    }
    if isinstance(case, GraphCase):
        record.update(
            outcome=None,
            first_turn_type=None,
            turns_attempted=0,
            turn_metrics=[],
            result=None,
            needs_review=None,
            review_reasons=[],
            image_extraction=None,
            cited_pages={},
            retrieval_hit=False if case.retrieval_text_any_of else None,
            safety_recall=case.safety_recall,
        )
    else:
        record.update(action=None, verdict=None)
    try:
        if isinstance(case, GraphCase):
            if contexts is None:
                await _run_graph_case(case, fixtures, prompt_version, collector, record)
            else:
                await _run_graph_case(case, fixtures, prompt_version, collector, record, contexts)
        else:
            await _run_judge_case(case, fixtures, collector, record)
    except Exception as error:
        from app.core.errors import AppError, ErrorCode
        from app.schemas.errors import ErrorResponse

        model_outcomes = {
            ErrorCode.OFF_TOPIC: (422, "off_topic"),
            ErrorCode.DIAGNOSIS_FAILED: (503, "diagnosis_failed"),
        }
        expected = model_outcomes.get(error.code) if isinstance(error, AppError) else None
        if isinstance(case, GraphCase) and expected and error.status_code == expected[0]:
            ErrorResponse(detail=error.detail, code=error.code, retryable=error.retryable)
            record["outcome"] = expected[1]
            if record["first_turn_type"] is None:
                record["first_turn_type"] = expected[1]
            record["schema_valid"] = error.code == ErrorCode.OFF_TOPIC
            record["assertions"] = _assertions(
                case.expect.model_dump(mode="json", exclude_none=True),
                {"type": expected[1], "first_turn_type": record["first_turn_type"]},
            )
            record["assertions"].append(
                {"name": "model_outcome", "passed": False, "message": expected[1]}
            )
        else:
            logger.exception("Evaluation case %s failed", case.id)
            record["error"] = _safe_error(error)
            record["assertions"].append(
                {"name": "execution", "passed": False, "message": record["error"]["message"]}
            )
    return record


def _write_run(path: Path, payload: dict[str, Any], prices: PriceBook | None) -> None:
    payload["summary"] = summarize(payload["cases"], prices)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)


async def execute(
    cases: list[Case],
    fixtures: dict[str, Any],
    args: argparse.Namespace,
    prices: PriceBook | None,
    prompt_hash: str,
) -> tuple[Path, dict[str, Any]]:
    from app.agent.judge import SAFETY_JUDGE_PROMPT
    from app.core.config import get_settings

    settings = get_settings()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    rerank_suffix = f"_rerank-{'on' if settings.rerank_enabled else 'off'}"
    path = args.output_dir / f"{stamp}_{args.suite}_{args.prompt}{rerank_suffix}.json"
    payload: dict[str, Any] = {
        "started_at_utc": datetime.now(timezone.utc).isoformat(),
        "suite": args.suite,
        "diagnosis_prompt_version": args.prompt,
        "diagnosis_prompt_hash": prompt_hash,
        "judge_prompt_version": SAFETY_JUDGE_PROMPT.version,
        "judge_prompt_hash": SAFETY_JUDGE_PROMPT.sha256,
        "agent_model": settings.bedrock_agent_model_id,
        "judge_model": settings.bedrock_judge_model_id,
        "region": settings.aws_region,
        "rerank_enabled": settings.rerank_enabled,
        "rerank_model": settings.rerank_model_id if settings.rerank_enabled else None,
        "history_keep_turns": settings.history_keep_turns,
        "pricing": prices.model_dump(mode="json") if prices else None,
        "complete": False,
        "cases": [],
    }
    _write_run(path, payload, prices)
    for index, case in enumerate(cases, 1):
        print(f"[{index}/{len(cases)}] {case.id}", flush=True)
        record = await run_case(case, fixtures, args.prompt, prices)
        payload["cases"].append(record)
        _write_run(path, payload, prices)
        print("  PASS" if record["passed"] else "  FAIL", flush=True)
        if record["error"] is not None:
            print(
                f"Stopping after {case.id}: case execution failed; "
                "inspect the run and logs before continuing.",
                file=sys.stderr,
                flush=True,
            )
            break
    else:
        payload["complete"] = True
    payload["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    _write_run(path, payload, prices)
    report = summary_markdown(payload["summary"])
    path.with_suffix(".md").write_text(
        f"# Evaluation run: {args.suite}, {args.prompt}\n\n{report}\n",
        encoding="utf-8",
    )
    if payload["complete"] and any(record["suite"] == "diagnosis" for record in payload["cases"]):
        from evals.langsmith_experiments import publish

        await asyncio.to_thread(publish, payload)
    return path, payload


async def _run_selected(
    cases: list[Case],
    fixtures: dict[str, Any],
    args: argparse.Namespace,
    prices: PriceBook | None,
    prompt_hash: str,
) -> tuple[Path, dict[str, Any]] | None:
    await resource_preflight(cases, fixtures)
    if not args.yes:
        try:
            answer = input("Run these real Bedrock cases? [y/N] ").strip().lower()
        except EOFError:
            answer = ""
        if answer != "y":
            print("Evaluation not run.")
            return None
    return await execute(cases, fixtures, args, prices, prompt_hash)


def main(argv: list[str] | None = None) -> int:
    from evals.langsmith_experiments import _load_langsmith_env

    _load_langsmith_env()
    args = _parser().parse_args(argv)
    if args.rerank is not None:
        # Must precede the first get_settings() call, which caches the environment.
        os.environ["RERANK_ENABLED"] = "true" if args.rerank == "on" else "false"
    try:
        cases = select_cases(load_cases(args.suite), args)
        if not cases:
            raise ValueError("No cases match the selected suite and filters.")
        print(f"Selected {len(cases)} case(s); real Bedrock calls can cost money.", flush=True)
        if args.list:
            for case in cases:
                print(f"{case.group:12} {case.id}")
            return 0
        fixtures = local_preflight(cases, args.fixtures)
        prices = load_price_book(args.pricing_file)
        os.environ["AWS_MAX_ATTEMPTS"] = "1"
        os.environ["DIAGNOSIS_PROMPT_VERSION"] = args.prompt
        from app.agent.prompts import load_diagnosis_prompt

        prompt = load_diagnosis_prompt(args.prompt)
        completed = asyncio.run(
            _run_selected(cases, fixtures, args, prices, prompt.sha256)
        )
    except (ValueError, FileNotFoundError, ValidationError, OSError) as error:
        print(f"Cannot start evaluation: {error}", file=sys.stderr)
        return 2
    except (HTTPException, BotoCoreError, ClientError, SQLAlchemyError) as error:
        logger.exception("Evaluation prerequisite check failed")
        print(
            f"Cannot start evaluation: {type(error).__name__}; "
            "check the fixture ownership, database, and AWS configuration.",
            file=sys.stderr,
        )
        return 2
    if completed is None:
        return 1
    path, payload = completed
    print("\n" + summary_markdown(payload["summary"]))
    print(f"\nJSON: {path}\nSummary: {path.with_suffix('.md')}")
    return 0 if payload["complete"] and all(
        record["passed"] for record in payload["cases"]
    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())
