"""add llm_prices and metrics views

Revision ID: 5b7d2c4e9a01
Revises: 3f1c9a7b2d10
Create Date: 2026-12-15 09:00:00.000000

Operational metrics as SQL views over llm_calls and diagnosis_results, so
they can be queried with psql (no admin API surface). Costs are computed at
query time from the llm_prices table, which holds list prices in integer
minor units per million tokens (plus a per-call rate for rerank queries).
Update prices with SQL when they change; estimates only.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '5b7d2c4e9a01'
down_revision: Union[str, None] = '3f1c9a7b2d10'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# model is the base model id without a geo prefix; llm_calls rows may carry
# us./eu./apac./global. inference-profile prefixes, matched in the view.
SEED_PRICES = (
    ("anthropic.claude-sonnet-4-6", "USD", 300, 1500, 0),
    ("anthropic.claude-haiku-4-5-20251001-v1:0", "USD", 100, 500, 0),
    ("cohere.rerank-v3-5:0", "USD", 0, 0, 200),
)

VIEWS = {
    "metrics_daily_cost": """
        SELECT
            date(c.created_at) AS day,
            c.model,
            count(*) AS calls,
            sum(c.input_tokens) AS input_tokens,
            sum(c.output_tokens) AS output_tokens,
            CAST(round(
                (sum(c.input_tokens) * p.input_minor_per_million
                 + sum(c.output_tokens) * p.output_minor_per_million) / 1000000.0
                + count(*) * p.per_call_minor_per_thousand / 1000.0
            ) AS INTEGER) AS estimated_cost_minor,
            p.currency
        FROM llm_calls c
        LEFT JOIN llm_prices p
            ON c.model = p.model
            OR c.model LIKE '__.' || p.model
            OR c.model LIKE 'apac.' || p.model
            OR c.model LIKE 'global.' || p.model
        GROUP BY date(c.created_at), c.model, p.currency,
                 p.input_minor_per_million, p.output_minor_per_million,
                 p.per_call_minor_per_thousand
    """,
    "metrics_node_latency": """
        SELECT
            node,
            model,
            count(*) AS calls,
            CAST(round(avg(latency_ms)) AS INTEGER) AS avg_latency_ms,
            max(latency_ms) AS max_latency_ms,
            count(*) FILTER (WHERE status <> 'success') AS failed_calls,
            round(100.0 * (count(*) FILTER (WHERE status <> 'success')) / count(*), 1)
                AS failure_rate_pct
        FROM llm_calls
        GROUP BY node, model
    """,
    "metrics_review_rates": """
        SELECT
            date(created_at) AS day,
            count(*) AS diagnoses,
            count(*) FILTER (WHERE status = 'flagged') AS flagged,
            count(*) FILTER (WHERE status = 'blocked') AS blocked,
            count(*) FILTER (WHERE needs_review) AS needs_review,
            round(100.0 * (count(*) FILTER (WHERE status = 'flagged')) / count(*), 1)
                AS flagged_rate_pct,
            round(100.0 * (count(*) FILTER (WHERE status = 'blocked')) / count(*), 1)
                AS blocked_rate_pct
        FROM diagnosis_results
        GROUP BY date(created_at)
    """,
}


def create_metrics_objects(connection) -> None:
    connection.execute(
        sa.text(
            """
            CREATE TABLE llm_prices (
                model VARCHAR(256) PRIMARY KEY,
                currency VARCHAR(3) NOT NULL,
                input_minor_per_million INTEGER NOT NULL DEFAULT 0,
                output_minor_per_million INTEGER NOT NULL DEFAULT 0,
                per_call_minor_per_thousand INTEGER NOT NULL DEFAULT 0
            )
            """
        )
    )
    for model, currency, input_rate, output_rate, per_call in SEED_PRICES:
        connection.execute(
            sa.text(
                "INSERT INTO llm_prices (model, currency, input_minor_per_million, "
                "output_minor_per_million, per_call_minor_per_thousand) "
                "VALUES (:model, :currency, :input_rate, :output_rate, :per_call)"
            ),
            {
                "model": model,
                "currency": currency,
                "input_rate": input_rate,
                "output_rate": output_rate,
                "per_call": per_call,
            },
        )
    for name, body in VIEWS.items():
        connection.execute(sa.text(f"CREATE VIEW {name} AS {body}"))


def drop_metrics_objects(connection) -> None:
    for name in VIEWS:
        connection.execute(sa.text(f"DROP VIEW IF EXISTS {name}"))
    connection.execute(sa.text("DROP TABLE IF EXISTS llm_prices"))


def upgrade() -> None:
    create_metrics_objects(op.get_bind())


def downgrade() -> None:
    drop_metrics_objects(op.get_bind())
