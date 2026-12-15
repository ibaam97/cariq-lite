import json
import logging

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.core.logging import JsonFormatter
from app.services import health


class FakeResult:
    def scalar_one(self):
        return 1


class FakeConnection:
    def __init__(self):
        self.statements = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def execute(self, statement):
        self.statements.append(str(statement))
        return FakeResult()


class FakeEngine:
    def __init__(self):
        self.connection = FakeConnection()

    def connect(self):
        return self.connection


@pytest.mark.asyncio
async def test_database_health_executes_select_one(monkeypatch):
    engine = FakeEngine()
    monkeypatch.setattr(health, "engine", engine)

    assert await health.database_is_healthy()
    assert engine.connection.statements == ["SELECT 1"]


@pytest.mark.asyncio
async def test_health_returns_503_when_database_is_unavailable(client, monkeypatch):
    async def unavailable():
        return False

    monkeypatch.setattr(health, "database_is_healthy", unavailable)

    response = await client.get("/api/health")

    assert response.status_code == 503
    assert response.json() == {"detail": "Service is temporarily unavailable."}


@pytest.mark.asyncio
async def test_request_log_contains_safe_fields_and_omits_query_values(
    client, monkeypatch, caplog
):
    async def available():
        return True

    monkeypatch.setattr(health, "database_is_healthy", available)
    with caplog.at_level(logging.INFO, logger="cariq.http"):
        response = await client.get("/api/health?password=do-not-log")

    assert response.status_code == 200
    request_log = next(
        record for record in caplog.records
        if record.name == "cariq.http" and getattr(record, "event", None) == "http_request"
    )
    payload = json.loads(JsonFormatter().format(request_log))
    assert payload["event"] == "http_request"
    assert payload["method"] == "GET"
    assert payload["path"] == "/api/health"
    assert payload["status"] == 200
    assert payload["latency_ms"] >= 0
    assert response.headers["X-Request-ID"] == payload["request_id"]
    assert "do-not-log" not in json.dumps(payload)


@pytest.mark.asyncio
async def test_unhandled_error_is_logged_without_error_text(client, monkeypatch, caplog):
    secret_value = "secret-value-must-not-be-logged"

    async def failed():
        raise SQLAlchemyError(secret_value)

    monkeypatch.setattr(health, "database_is_healthy", failed)
    with caplog.at_level(logging.ERROR, logger="cariq.http"):
        response = await client.get("/api/health")

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error."}
    assert "secret-value-must-not-be-logged" not in caplog.text
    assert "Unhandled request exception" in caplog.text
