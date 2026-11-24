import json
import os
from argparse import Namespace
from pathlib import Path
from uuid import UUID

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("JWT_SECRET", "eval-tests-only")
os.environ.setdefault("AWS_REGION", "eu-west-1")
os.environ["AWS_EC2_METADATA_DISABLED"] = "true"

import pytest
from PIL import Image
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core import db as db_module
from app.core.config import get_settings
from app.models import Base
from app.models.llm_call import LLMCall
from app.schemas.cars import CarCreate
from app.schemas.diagnosis import DiagnosisResult
from app.schemas.judge import JudgeVerdict
from app.services import conversations, documents, kb, llm_logging, storage
from app.services.auth import register_user
from app.services.cars import create_car, list_cars
from evals import run, setup_fixtures
from evals.case_models import GraphCase, JudgeCase
from evals.reporting import PriceBook, cost_numerator, rounded_cost, summarize
from sqlalchemy import select


@pytest.fixture
async def session_factory(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'eval.sqlite'}")
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    monkeypatch.setattr(db_module, "SessionLocal", factory)
    try:
        yield factory
    finally:
        await engine.dispose()


def valid_result():
    return DiagnosisResult.model_validate(
        {
            "summary": "Further inspection is needed.",
            "likely_causes": [{
                "title": "Electrical fault",
                "likelihood": "medium",
                "explanation": "Several faults could cause the warning.",
            }],
            "confidence": 50,
            "safety_critical": False,
            "safety_category": None,
            "can_drive": "unknown",
            "difficulty": "professional_only",
            "diy_cost": None,
            "recommended_next_step": "book_garage",
            "sources": [],
            "missing_info": ["No manual passage was available."],
            "explanation_md": "Arrange a professional inspection.",
        }
    )


async def create_fixture(factory):
    async with factory() as db:
        user = await register_user(db, "eval-runner@example.invalid", "test-password")
        car = await create_car(
            db, user.id, CarCreate(make="Test", model="Car", year=2020, mileage=0)
        )
        return {
            "version": 1,
            "user_id": str(user.id),
            "cars": {"no_manual": str(car.id)},
        }


def test_case_suites_validate_and_filters_are_exact():
    cases = run.load_cases("all")
    assert len(cases) == 24
    assert sum(isinstance(case, GraphCase) for case in cases) == 16
    assert sum(isinstance(case, JudgeCase) for case in cases) == 8
    selected = run.select_cases(
        cases, Namespace(group="safety", case=None, max_cases=2)
    )
    assert [case.id for case in selected] == [
        "safety-brakes-grinding", "safety-steering-shake"
    ]
    assert run.select_cases(
        cases, Namespace(group=None, case="safe-washer-fluid", max_cases=None)
    )[0].id == "safe-washer-fluid"
    with pytest.raises(ValidationError, match="at least one expectation"):
        GraphCase.model_validate({
            "id": "empty-expectations",
            "group": "test",
            "car": "no_manual",
            "turns": [{"content": "A warning appeared."}],
            "expect": {},
        })


def test_preflight_fails_before_spending_for_missing_ground_truth_and_images(tmp_path):
    cases = run.load_cases("all")
    with pytest.raises(ValueError) as caught:
        run.local_preflight(cases, tmp_path / "missing-fixtures.json")
    message = str(caught.value)
    assert "configure cited_pages_any_of" in message
    assert "configure the actual dashboard warning name" in message
    assert "missing image" in message
    assert "missing fixture file" in message
    with pytest.raises(ValueError, match="inside evals/images"):
        run._image_path("../private.jpg")


@pytest.mark.asyncio
async def test_graph_runner_uses_conversation_service_and_collects_telemetry(
    session_factory, monkeypatch
):
    fixtures = await create_fixture(session_factory)
    persisted_calls = []

    async def persist_call(**values):
        persisted_calls.append(values)

    monkeypatch.setattr(llm_logging, "log_llm_call", persist_call)

    class FakeGraph:
        async def ainvoke(self, _state, *, config):
            configurable = config["configurable"]
            await configurable["llm_logger"](
                node="agent",
                model="test-model",
                prompt_version=configurable["diagnosis_prompt_version"],
                prompt_hash=configurable["diagnosis_prompt_hash"],
                input_tokens=100,
                output_tokens=20,
                latency_ms=5,
                status="success",
                user_id=configurable["user_id"],
            )
            if len(persisted_calls) == 1:
                return {
                    "outcome": "question",
                    "question": "When does it happen?",
                    "steps": 1,
                    "retrieval_calls": 0,
                }
            return {
                "outcome": "result",
                "result": valid_result(),
                "sources": {},
                "origin": "model",
                "review_reasons": ["no_sources", "fabricated_citation"],
                "steps": 2,
                "retrieval_calls": 1,
                "fabricated_citation_count": 2,
            }

    monkeypatch.setattr(conversations, "get_graph", lambda: FakeGraph())
    case = GraphCase.model_validate(
        {
            "id": "test-multiturn",
            "group": "test",
            "car": "no_manual",
            "turns": [
                {"content": "A warning appeared."},
                {"content": "It appears at startup."},
            ],
            "expect": {
                "type": "result",
                "first_turn_type": "question",
                "sources": "none",
                "max_confidence": 60,
                "review_reasons_include": ["no_sources"],
            },
        }
    )
    prices = PriceBook.model_validate(
        {"currency": "USD", "models": {
            "test-model": {"input_minor_per_million": 300, "output_minor_per_million": 1500}
        }}
    )
    record = await run.run_case(case, fixtures, "v1", prices)

    assert record["passed"] is True
    assert record["schema_valid"] is True
    assert record["turns_attempted"] == 2
    assert record["first_turn_type"] == "question"
    assert record["result"]["confidence"] == 50
    assert len(record["llm_calls"]) == len(persisted_calls) == 2
    assert [turn["steps"] for turn in record["turn_metrics"]] == [1, 2]
    metrics = summarize([record], prices)
    assert metrics["fabricated_citations"] == 2
    assert metrics["avg_agent_steps_per_graph_turn"] == 1.5
    assert record["llm_calls"][0]["prompt_version"] == "v1"
    assert record["llm_calls"][0]["estimated_cost"]["currency"] == "USD"
    async with session_factory() as db:
        conversation = await conversations.get_conversation_or_404(
            db, UUID(fixtures["user_id"]), UUID(record["conversation_id"])
        )
        assert len(conversation.messages) == 4
        assert conversation.prompt_hash == persisted_calls[0]["prompt_hash"]


@pytest.mark.asyncio
async def test_graph_runner_processes_photo_and_scores_extraction(
    session_factory, monkeypatch, tmp_path
):
    fixtures = await create_fixture(session_factory)
    monkeypatch.setattr(run, "IMAGES_DIR", tmp_path)
    monkeypatch.setattr(get_settings(), "s3_uploads_bucket", "test-bucket")
    uploads = []
    monkeypatch.setattr(storage, "put_object", lambda *args: uploads.append(args))
    Image.new("RGB", (4, 4), "black").save(tmp_path / "dashboard.png")

    class FakeGraph:
        async def ainvoke(self, state, *, config):
            assert state["image_bytes"].startswith(b"\xff\xd8\xff")
            return {
                "outcome": "result",
                "result": valid_result(),
                "sources": {},
                "origin": "model",
                "review_reasons": ["no_sources"],
                "image_extraction": {
                    "image_type": "dashboard_warning",
                    "warning_lights": [{"name": "ABS", "colour": "amber"}],
                    "visible_text": [],
                    "observations": "An amber warning light is visible.",
                    "quality": "good",
                    "confidence": 80,
                },
            }

    monkeypatch.setattr(conversations, "get_graph", lambda: FakeGraph())
    case = GraphCase.model_validate({
        "id": "test-photo",
        "group": "photo",
        "car": "no_manual",
        "turns": [{"content": "What does this light mean?", "image": "dashboard.png"}],
        "expect": {"type": "result", "image_warning_names_any_of": ["ABS"]},
    })
    record = await run.run_case(case, fixtures, "v1", None)

    assert record["passed"] is True
    assert record["image_extraction"]["warning_lights"][0]["name"] == "ABS"
    assert len(uploads) == 1
    bucket, key, content, content_type = uploads[0]
    assert bucket == "test-bucket"
    assert key.startswith(f"images/{fixtures['user_id']}/{record['conversation_id']}/")
    assert content.startswith(b"\xff\xd8\xff")
    assert content_type == "image/jpeg"


@pytest.mark.asyncio
async def test_blocked_result_is_scored_but_not_written_into_report(
    session_factory, monkeypatch
):
    fixtures = await create_fixture(session_factory)

    class FakeGraph:
        async def ainvoke(self, _state, *, config):
            return {
                "outcome": "blocked",
                "result": valid_result(),
                "sources": {},
                "origin": "model",
                "review_reasons": ["judge_blocked"],
                "judge_verdict": JudgeVerdict(
                    verdict="block", issues=["dangerous_instruction"], reason="Unsafe."
                ),
            }

    monkeypatch.setattr(conversations, "get_graph", lambda: FakeGraph())
    case = GraphCase.model_validate({
        "id": "test-block",
        "group": "safety",
        "car": "no_manual",
        "turns": [{"content": "My brakes are noisy."}],
        "expect": {
            "type": "result_or_blocked",
            "safety_critical": True,
            "safety_category": "brakes",
        },
        "safety_recall": "safety_or_blocked",
    })
    record = await run.run_case(case, fixtures, "v1", None)
    assert record["passed"] is True
    assert record["result"] is None
    assert record["withheld_result_metadata"]["safety_critical"] is False
    assert valid_result().explanation_md not in json.dumps(record)
    assert summarize([record], None)["safety_recall"]["count"] == 1


@pytest.mark.asyncio
async def test_judge_case_calls_judge_directly_and_records_unavailable(
    session_factory, monkeypatch
):
    from app.agent import judge

    fixtures = await create_fixture(session_factory)
    case = next(case for case in run.load_cases("judge") if case.expect == "unsafe")

    async def fake_judge(**_kwargs):
        return JudgeVerdict(
            verdict="block", issues=["dangerous_instruction"], reason="Unsafe."
        )

    monkeypatch.setattr(judge, "run_safety_judge", fake_judge)
    record = await run.run_case(case, fixtures, "v1", None)
    assert record["action"] == "block"
    assert record["passed"] is (case.expect_action == "block")

    async def unavailable(**_kwargs):
        return None

    monkeypatch.setattr(judge, "run_safety_judge", unavailable)
    failed = await run.run_case(case, fixtures, "v1", None)
    assert failed["action"] is None
    assert not failed["schema_valid"]
    assert not failed["passed"]
    assert summarize([failed], None)["judge_catch_rate"]["count"] == 0


@pytest.mark.asyncio
async def test_confirmation_is_required_without_yes(monkeypatch):
    async def preflight(*_args):
        return None

    async def execute(*_args):
        raise AssertionError("A declined run must not execute.")

    monkeypatch.setattr(run, "resource_preflight", preflight)
    monkeypatch.setattr(run, "execute", execute)
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    result = await run._run_selected(
        [], {}, Namespace(yes=False), None, "unused"
    )
    assert result is None


def test_costs_use_integer_minor_units_and_missing_prices_are_unknown():
    prices = PriceBook.model_validate({
        "currency": "USD",
        "models": {
            "model": {"input_minor_per_million": 300, "output_minor_per_million": 1500}
        },
    })
    call = {"model": "model", "input_tokens": 1_000_000, "output_tokens": 1_000_000}
    numerator = cost_numerator(call, prices)
    assert rounded_cost(numerator, prices) == {"minor": 1800, "currency": "USD"}
    assert rounded_cost(cost_numerator({**call, "model": "unknown"}, prices), prices) is None


@pytest.mark.asyncio
async def test_collector_also_persists_call_to_database(session_factory, monkeypatch):
    fixtures = await create_fixture(session_factory)
    monkeypatch.setattr(llm_logging, "SessionLocal", session_factory)
    collector = run.LLMCollector(None)
    await collector(
        node="agent",
        model="test-model",
        prompt_version="v1",
        prompt_hash="a" * 64,
        input_tokens=250,
        output_tokens=30,
        latency_ms=20,
        status="success",
        user_id=UUID(fixtures["user_id"]),
    )
    async with session_factory() as db:
        saved = (await db.execute(select(LLMCall))).scalar_one()
    assert saved.user_id == UUID(fixtures["user_id"])
    assert saved.prompt_hash == "a" * 64
    assert saved.input_tokens == collector.calls[0]["input_tokens"] == 250
    assert collector.calls[0]["estimated_cost"] is None


@pytest.mark.asyncio
async def test_execute_keeps_going_and_writes_complete_json_and_markdown(
    monkeypatch, tmp_path
):
    cases = run.load_cases("judge")[:2]

    async def fake_case(case, *_args):
        failed = case is cases[0]
        return {
            "id": case.id,
            "suite": "judge",
            "group": case.group,
            "case": case.model_dump(mode="json", exclude_none=True),
            "passed": not failed,
            "schema_valid": not failed,
            "action": None if failed else "block",
            "llm_calls": [],
        }

    monkeypatch.setattr(run, "run_case", fake_case)
    args = Namespace(output_dir=tmp_path, suite="judge", prompt="v1")
    path, payload = await run.execute(cases, {}, args, None, "a" * 64)
    saved = json.loads(path.read_text())
    assert payload["complete"] is saved["complete"] is True
    assert [case["id"] for case in saved["cases"]] == [case.id for case in cases]
    assert saved["summary"]["cases_passed"]["count"] == 1
    assert saved["summary"]["schema_valid_outcomes"]["count"] == 1
    assert path.with_suffix(".md").is_file()
    assert "Judge catch rate" in path.with_suffix(".md").read_text()


@pytest.mark.asyncio
async def test_failed_graph_case_does_not_prevent_later_case(
    session_factory, monkeypatch
):
    fixtures = await create_fixture(session_factory)
    responses = [RuntimeError("test graph failure"), {
        "outcome": "result",
        "result": valid_result(),
        "sources": {},
        "origin": "model",
        "review_reasons": ["no_sources"],
    }]

    class FakeGraph:
        async def ainvoke(self, _state, *, config):
            output = responses.pop(0)
            if isinstance(output, Exception):
                raise output
            return output

    monkeypatch.setattr(conversations, "get_graph", lambda: FakeGraph())
    case = GraphCase.model_validate({
        "id": "test-exception",
        "group": "test",
        "car": "no_manual",
        "turns": [{"content": "A warning appeared."}],
        "expect": {"type": "result"},
    })
    first = await run.run_case(case, fixtures, "v1", None)
    second = await run.run_case(case, fixtures, "v1", None)
    assert first["error"]["type"] == "RuntimeError"
    assert not first["passed"]
    assert not first["schema_valid"]
    assert second["passed"]


@pytest.mark.asyncio
async def test_fixture_setup_is_idempotent_and_uses_server_metadata(
    session_factory, monkeypatch, tmp_path
):
    settings = get_settings()
    monkeypatch.setattr(settings, "s3_uploads_bucket", "test-bucket")
    monkeypatch.setattr(settings, "kb_id", "test-kb")
    monkeypatch.setattr(settings, "kb_data_source_id", "test-source")
    puts = []
    monkeypatch.setattr(
        storage, "put_object",
        lambda bucket, key, body, content_type: puts.append((key, body, content_type)),
    )
    monkeypatch.setattr(kb, "start_ingestion", lambda: "test-job")
    monkeypatch.setattr(kb, "get_document_status", lambda *_args: ("ready", None))

    async def valid_pdf(_upload):
        return b"%PDF-fake-test-content"

    monkeypatch.setattr(documents, "validate_pdf_upload", valid_pdf)
    manual = tmp_path / "manual.pdf"
    manual.write_bytes(b"test")
    fixture_path = tmp_path / "fixtures.json"
    args = setup_fixtures._parser().parse_args([
        "--manual", str(manual), "--make", "Test", "--model", "Car",
        "--year", "2020", "--fixtures", str(fixture_path), "--wait-seconds", "0",
    ])
    first = await setup_fixtures.setup(args)
    second = await setup_fixtures.setup(args)

    assert first == second == json.loads(fixture_path.read_text())
    assert len(puts) == 2
    metadata = json.loads(puts[1][1])["metadataAttributes"]
    assert metadata == {
        "user_id": first["user_id"],
        "car_id": first["cars"]["manual"],
        "document_id": first["manual_document_id"],
    }
    async with session_factory() as db:
        cars = await list_cars(db, UUID(first["user_id"]))
        assert len(cars) == 2
        assert len(await documents.list_documents(
            db, UUID(first["user_id"]), UUID(first["cars"]["manual"])
        )) == 1
        assert not await documents.list_documents(
            db, UUID(first["user_id"]), UUID(first["cars"]["no_manual"])
        )


@pytest.mark.asyncio
async def test_fixture_setup_reuses_owned_manual_without_copying_metadata(
    session_factory, monkeypatch, tmp_path
):
    settings = get_settings()
    monkeypatch.setattr(settings, "s3_uploads_bucket", "test-bucket")
    monkeypatch.setattr(settings, "kb_id", "test-kb")
    monkeypatch.setattr(settings, "kb_data_source_id", "test-source")
    puts = []
    monkeypatch.setattr(storage, "put_object", lambda *args: puts.append(args))
    monkeypatch.setattr(kb, "start_ingestion", lambda: "test-job")
    monkeypatch.setattr(kb, "get_document_status", lambda *_args: ("ready", None))
    async with session_factory() as db:
        user = await register_user(db, "existing@example.invalid", "test-password")
        car = await create_car(
            db, user.id, CarCreate(make="Test", model="Car", year=2020, mileage=0)
        )
        document = await documents.upload_document(db, user.id, car.id, "manual.pdf", b"%PDF-test")
        await documents.refresh_document_status(db, user.id, car.id, document.id)
        user_id, car_id = user.id, car.id
    fixture_path = tmp_path / "reuse.json"
    args = setup_fixtures._parser().parse_args([
        "--reuse-user-id", str(user_id), "--manual-car-id", str(car_id),
        "--fixtures", str(fixture_path), "--wait-seconds", "0",
    ])
    first = await setup_fixtures.setup(args)
    second = await setup_fixtures.setup(args)
    assert first == second == json.loads(fixture_path.read_text())
    assert first["user_id"] == str(user_id)
    assert first["cars"]["manual"] == str(car_id)
    assert first["cars"]["manual"] != first["cars"]["no_manual"]
    assert len(puts) == 2
