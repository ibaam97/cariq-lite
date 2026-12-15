import json
import logging
from uuid import UUID

import pytest

from app.core.logging import (
    JsonFormatter,
    bind_request_id,
    configure_logging,
    current_request_id,
    log_event,
    reset_request_id,
)
from app.services import conversations as conversation_service
from tests.test_conversations import (
    ScriptedGraph,
    create_car,
    create_conversation,
    question_output,
    register,
)


def test_json_formatter_emits_one_object_with_request_id_and_event_fields():
    configure_logging()
    logger = logging.getLogger("tests.logging")
    records = []
    handler = logging.Handler()
    handler.emit = records.append
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    token = bind_request_id("req-123")
    try:
        log_event(logger, "rerank", applied=True, candidates=10, kept=4)
    finally:
        reset_request_id(token)
        logger.removeHandler(handler)

    line = JsonFormatter().format(records[0])
    payload = json.loads(line)
    assert line.count("\n") == 0
    assert payload["event"] == "rerank"
    assert payload["message"] == "rerank"
    assert payload["request_id"] == "req-123"
    assert payload["applied"] is True and payload["kept"] == 4
    assert payload["level"] == "INFO" and payload["logger"] == "tests.logging"
    assert payload["ts"].endswith("+00:00")
    assert current_request_id() is None


@pytest.mark.asyncio
async def test_turn_trace_id_matches_request_id_and_carries_ids_only(client, monkeypatch):
    token = await register(client, "trace-driver@example.com")
    car_id = await create_car(client, token)
    conversation_id = await create_conversation(client, token, car_id)
    graph = ScriptedGraph([question_output()])
    monkeypatch.setattr(conversation_service, "get_graph", lambda: graph)
    secret_text = "My brakes grind every morning on the school run"

    response = await client.post(
        f"/api/conversations/{conversation_id}/messages",
        headers={"Authorization": f"Bearer {token}"},
        data={"content": secret_text},
    )

    assert response.status_code == 200
    config = graph.inputs[0][1]
    request_id = response.headers["X-Request-ID"]
    assert config["run_id"] == UUID(request_id)
    assert config["run_name"] == "diagnosis_turn"
    assert config["metadata"]["request_id"] == request_id
    assert config["metadata"]["conversation_id"] == conversation_id
    assert config["metadata"]["prompt_version"] == config["configurable"]["diagnosis_prompt_version"]
    assert config["metadata"]["user_turn"] == 1
    assert f"prompt:{config['metadata']['prompt_version']}" in config["tags"]
    assert f"conversation:{conversation_id}" in config["tags"]
    serialised = json.dumps({"tags": config["tags"], "metadata": config["metadata"]})
    assert secret_text not in serialised
    assert "brakes" not in serialised


@pytest.mark.asyncio
async def test_request_id_is_cleared_after_the_request(client):
    await client.get("/api/health")
    assert current_request_id() is None
