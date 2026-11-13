import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.schemas.diagnosis import DiagnosisResult
from app.services import conversations as conversation_service


async def register(client, email: str) -> str:
    response = await client.post(
        "/auth/register",
        json={"email": email, "password": "correct-horse"},
    )
    assert response.status_code == 201
    return response.json()["access_token"]


async def create_car(client, token: str) -> str:
    response = await client.post(
        "/cars",
        headers={"Authorization": f"Bearer {token}"},
        json={"make": "Volvo", "model": "V60", "year": 2022, "mileage": 25000},
    )
    assert response.status_code == 201
    return response.json()["id"]


async def create_conversation(client, token: str, car_id: str) -> str:
    response = await client.post(
        f"/cars/{car_id}/conversations",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 201
    return response.json()["id"]


def valid_result():
    return DiagnosisResult.model_validate(
        {
            "summary": "Further inspection is needed.",
            "likely_causes": [
                {
                    "title": "Loose electrical connection",
                    "likelihood": "medium",
                    "explanation": "A loose connection can cause this symptom.",
                }
            ],
            "confidence": 55,
            "safety_critical": False,
            "safety_category": None,
            "can_drive": "unknown",
            "difficulty": "diy_moderate",
            "diy_cost": None,
            "recommended_next_step": "book_garage",
            "sources": [],
            "missing_info": ["No relevant manual passage was found."],
            "explanation_md": "Arrange an inspection to confirm the cause.",
        }
    )


class ScriptedGraph:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.inputs = []

    async def ainvoke(self, input, *, config):
        self.inputs.append((input, config))
        return self.outputs.pop(0)


def question_output(question="When does the warning appear?"):
    return {"outcome": "question", "question": question}


def result_output():
    return {
        "outcome": "result",
        "result": valid_result(),
        "sources": {},
        "origin": "model",
        "review_reasons": ["no_sources"],
    }


@pytest.mark.asyncio
async def test_other_user_gets_404_for_conversation_read_and_message(client):
    owner_token = await register(client, "conversation-owner@example.com")
    other_token = await register(client, "conversation-other@example.com")
    car_id = await create_car(client, owner_token)
    conversation_id = await create_conversation(client, owner_token, car_id)

    read = await client.get(
        f"/conversations/{conversation_id}",
        headers={"Authorization": f"Bearer {other_token}"},
    )
    send = await client.post(
        f"/conversations/{conversation_id}/messages",
        headers={"Authorization": f"Bearer {other_token}"},
        json={"content": "What does this warning mean?"},
    )

    assert read.status_code == 404
    assert send.status_code == 404


@pytest.mark.asyncio
async def test_other_user_cannot_create_conversation_for_car(client):
    owner_token = await register(client, "car-owner@example.com")
    other_token = await register(client, "car-other@example.com")
    car_id = await create_car(client, owner_token)

    response = await client.post(
        f"/cars/{car_id}/conversations",
        headers={"Authorization": f"Bearer {other_token}"},
    )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_question_and_result_turns_persist_user_owned_history(client, monkeypatch):
    token = await register(client, "conversation-driver@example.com")
    car_id = await create_car(client, token)
    conversation_id = await create_conversation(client, token, car_id)
    graph = ScriptedGraph([question_output(), result_output()])
    monkeypatch.setattr(conversation_service, "get_graph", lambda: graph)
    headers = {"Authorization": f"Bearer {token}"}

    question = await client.post(
        f"/conversations/{conversation_id}/messages",
        headers=headers,
        json={"content": "A warning appeared."},
    )
    result = await client.post(
        f"/conversations/{conversation_id}/messages",
        headers=headers,
        json={"content": "It appears when I start the car."},
    )
    fetched = await client.get(
        f"/conversations/{conversation_id}", headers=headers
    )

    assert question.status_code == 200
    assert question.json() == {
        "type": "question",
        "question": "When does the warning appear?",
    }
    assert result.status_code == 200
    assert result.json()["type"] == "result"
    assert result.json()["needs_review"] is True
    assert fetched.status_code == 200
    body = fetched.json()
    assert body["status"] == "complete"
    assert [message["role"] for message in body["messages"]] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert body["messages"][1]["content"] == "When does the warning appear?"
    history = graph.inputs[1][0]["messages"]
    assert [type(message) for message in history] == [
        HumanMessage,
        AIMessage,
        HumanMessage,
    ]
    assert all(not getattr(message, "tool_calls", []) for message in history)


@pytest.mark.asyncio
async def test_failed_graph_turn_does_not_persist_messages(client, monkeypatch):
    token = await register(client, "failed-turn@example.com")
    car_id = await create_car(client, token)
    conversation_id = await create_conversation(client, token, car_id)
    monkeypatch.setattr(
        conversation_service,
        "get_graph",
        lambda: ScriptedGraph([{"outcome": "failed"}]),
    )
    headers = {"Authorization": f"Bearer {token}"}

    response = await client.post(
        f"/conversations/{conversation_id}/messages",
        headers=headers,
        json={"content": "The check-engine light is on."},
    )
    fetched = await client.get(
        f"/conversations/{conversation_id}", headers=headers
    )

    assert response.status_code == 422
    assert response.json()["retryable"] is True
    assert fetched.status_code == 200
    assert fetched.json()["status"] == "active"
    assert fetched.json()["messages"] == []


@pytest.mark.asyncio
async def test_sixth_user_turn_forces_terminal_diagnosis(client, monkeypatch):
    token = await register(client, "turn-limit@example.com")
    car_id = await create_car(client, token)
    conversation_id = await create_conversation(client, token, car_id)
    graph = ScriptedGraph(
        [question_output(f"Question {index}?") for index in range(1, 6)]
        + [result_output()]
    )
    monkeypatch.setattr(conversation_service, "get_graph", lambda: graph)
    headers = {"Authorization": f"Bearer {token}"}

    for index in range(1, 7):
        response = await client.post(
            f"/conversations/{conversation_id}/messages",
            headers=headers,
            json={"content": f"Answer {index}."},
        )
        assert response.status_code == 200

    assert graph.inputs[-1][0]["force_submit"] is True
    assert all(
        invocation[0]["force_submit"] is False
        for invocation in graph.inputs[:-1]
    )
    assert graph.inputs[-1][1]["configurable"]["user_id"]
