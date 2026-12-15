import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from app.models import Base

MIGRATION = (
    Path(__file__).resolve().parents[1]
    / "alembic/versions/5b7d2c4e9a01_add_llm_prices_and_metrics_views.py"
)


def load_migration():
    spec = importlib.util.spec_from_file_location("metrics_migration", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def connection():
    migration = load_migration()
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        Base.metadata.create_all(
            conn,
            tables=[t for t in Base.metadata.sorted_tables if t.name != "llm_prices"],
        )
        migration.create_metrics_objects(conn)
        yield conn
    engine.dispose()


def insert_call(conn, *, node, model, input_tokens, output_tokens, latency_ms, status, created_at):
    conn.execute(
        text(
            "INSERT INTO llm_calls (id, node, model, prompt_version, prompt_hash, input_tokens, "
            "output_tokens, currency, latency_ms, status, created_at) VALUES (:id, :node, :model, "
            "'v1', 'hash', :input_tokens, :output_tokens, 'GBP', :latency_ms, :status, :created_at)"
        ),
        {
            "id": uuid4().hex, "node": node, "model": model, "input_tokens": input_tokens,
            "output_tokens": output_tokens, "latency_ms": latency_ms, "status": status,
            "created_at": created_at.isoformat(sep=" "),
        },
    )


def test_daily_cost_uses_list_prices_across_geo_prefixes_and_per_call_rates(connection):
    day = datetime(2026, 12, 15, 10, tzinfo=timezone.utc)
    insert_call(connection, node="agent", model="us.anthropic.claude-sonnet-4-6",
                input_tokens=1_000_000, output_tokens=100_000, latency_ms=5000,
                status="success", created_at=day)
    insert_call(connection, node="agent", model="us.anthropic.claude-sonnet-4-6",
                input_tokens=0, output_tokens=0, latency_ms=100, status="failed", created_at=day)
    for _ in range(5):
        insert_call(connection, node="rerank", model="cohere.rerank-v3-5:0",
                    input_tokens=0, output_tokens=0, latency_ms=700, status="success",
                    created_at=day)
    insert_call(connection, node="topic_check", model="us.unknown.model-v1:0",
                input_tokens=10, output_tokens=1, latency_ms=50, status="success",
                created_at=day - timedelta(days=1))

    rows = {
        (row.day, row.model): row
        for row in connection.execute(text("SELECT * FROM metrics_daily_cost")).mappings()
    }
    sonnet = rows[("2026-12-15", "us.anthropic.claude-sonnet-4-6")]
    # 1M input at 300 minor/M + 100k output at 1500 minor/M = 300 + 150.
    assert sonnet["calls"] == 2 and sonnet["estimated_cost_minor"] == 450
    assert sonnet["currency"] == "USD"
    rerank = rows[("2026-12-15", "cohere.rerank-v3-5:0")]
    # Five queries at 200 minor per thousand = 1.0 minor unit.
    assert rerank["estimated_cost_minor"] == 1
    unknown = rows[("2026-12-14", "us.unknown.model-v1:0")]
    assert unknown["estimated_cost_minor"] is None and unknown["currency"] is None


def test_node_latency_and_failure_rate_per_node(connection):
    now = datetime.now(timezone.utc)
    for latency, status in ((1000, "success"), (3000, "success"), (200, "failed")):
        insert_call(connection, node="safety_judge", model="haiku", input_tokens=1,
                    output_tokens=1, latency_ms=latency, status=status, created_at=now)

    row = connection.execute(
        text("SELECT * FROM metrics_node_latency WHERE node = 'safety_judge'")
    ).mappings().one()
    assert row["calls"] == 3
    assert row["avg_latency_ms"] == 1400
    assert row["max_latency_ms"] == 3000
    assert row["failed_calls"] == 1
    assert float(row["failure_rate_pct"]) == pytest.approx(33.3)


def test_review_rates_count_flagged_and_blocked_per_day(connection):
    day = datetime(2026, 12, 15, 9, tzinfo=timezone.utc)
    for status, needs_review in (("ok", 0), ("flagged", 1), ("flagged", 1), ("blocked", 1)):
        connection.execute(
            text(
                "INSERT INTO diagnosis_results (id, conversation_id, result, sources, origin, status, "
                "needs_review, review_reasons, safety_filter_matches, created_at) VALUES "
                "(:id, :conversation_id, '{}', '[]', 'model', :status, :needs_review, '[]', '[]', "
                ":created_at)"
            ),
            {"id": uuid4().hex, "conversation_id": uuid4().hex, "status": status,
             "needs_review": needs_review, "created_at": day.isoformat(sep=" ")},
        )

    row = connection.execute(text("SELECT * FROM metrics_review_rates")).mappings().one()
    assert row["day"] == "2026-12-15"
    assert (row["diagnoses"], row["flagged"], row["blocked"], row["needs_review"]) == (4, 2, 1, 3)
    assert float(row["flagged_rate_pct"]) == 50.0
    assert float(row["blocked_rate_pct"]) == 25.0
