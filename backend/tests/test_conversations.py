import pytest
from io import BytesIO
from uuid import UUID

from botocore.exceptions import ClientError
from langchain_core.messages import AIMessage, HumanMessage
from PIL import Image

from app.agent.judge import SAFE_FALLBACK_MESSAGE, SAFETY_JUDGE_PROMPT
from app.agent.topic import OFF_TOPIC_MESSAGE, TOPIC_UNAVAILABLE_MESSAGE
from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import decode_token
from app.main import app
from app.schemas.diagnosis import DiagnosisResult
from app.schemas.image import ImageExtraction
from app.services import conversations as conversation_service


def test_graph_timeout_stays_below_cloudfront_origin_timeout():
    assert conversation_service.GRAPH_TIMEOUT_SECONDS == 55


async def register(client, email: str) -> str:
    response = await client.post(
        "/api/auth/register",
        json={"email": email, "password": "correct-horse"},
    )
    assert response.status_code == 201
    return response.json()["access_token"]


async def create_car(client, token: str) -> str:
    response = await client.post(
        "/api/cars",
        headers={"Authorization": f"Bearer {token}"},
        json={"make": "Volvo", "model": "V60", "year": 2022, "mileage": 25000},
    )
    assert response.status_code == 201
    return response.json()["id"]


async def create_conversation(client, token: str, car_id: str) -> str:
    response = await client.post(
        f"/api/cars/{car_id}/conversations",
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
        output = self.outputs.pop(0)
        if isinstance(output, Exception):
            raise output
        return output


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
@pytest.mark.parametrize(
    ("outcome", "status_code", "detail", "code", "retryable"),
    [
        ("off_topic", 422, OFF_TOPIC_MESSAGE, "off_topic", False),
        (
            "topic_unavailable", 503, TOPIC_UNAVAILABLE_MESSAGE,
            "topic_check_unavailable", True,
        ),
    ],
)
async def test_topic_rejection_keeps_turn_and_image_slots_available(
    client, monkeypatch, outcome, status_code, detail, code, retryable
):
    token = await register(client, "topic-gate@example.com")
    car_id = await create_car(client, token)
    conversation_id = await create_conversation(client, token, car_id)
    graph = ScriptedGraph([{"outcome": outcome}, question_output()])
    monkeypatch.setattr(conversation_service, "get_graph", lambda: graph)
    puts, deletes = [], []
    monkeypatch.setattr(
        conversation_service.storage, "put_object", lambda *args: puts.append(args)
    )
    monkeypatch.setattr(
        conversation_service.storage, "delete_object", lambda *args: deletes.append(args)
    )
    headers = {"Authorization": f"Bearer {token}"}
    path = f"/api/conversations/{conversation_id}"

    response = await client.post(
        f"{path}/messages", headers=headers,
        data={"content": "Write a poem."},
        files={"image": ("photo.jpg", make_jpeg(), "image/jpeg")},
    )
    assert response.status_code == status_code
    assert response.json() == {
        "detail": detail, "code": code, "retryable": retryable,
    }
    assert deletes == [(puts[0][0], puts[0][1])]
    fetched = await client.get(path, headers=headers)
    assert fetched.json()["status"] == "active"
    assert fetched.json()["messages"] == []

    accepted = await client.post(
        f"{path}/messages", headers=headers, data={"content": "A warning appeared."}
    )
    assert accepted.status_code == 200
    assert graph.inputs[1][0]["user_messages"] == ["A warning appeared."]
    assert graph.inputs[1][0]["force_submit"] is False
    assert graph.inputs[1][1]["configurable"]["prior_image_context"] == []


@pytest.mark.asyncio
async def test_other_user_gets_404_for_conversation_read_and_message(client):
    owner_token = await register(client, "conversation-owner@example.com")
    other_token = await register(client, "conversation-other@example.com")
    car_id = await create_car(client, owner_token)
    conversation_id = await create_conversation(client, owner_token, car_id)

    read = await client.get(
        f"/api/conversations/{conversation_id}",
        headers={"Authorization": f"Bearer {other_token}"},
    )
    send = await client.post(
        f"/api/conversations/{conversation_id}/messages",
        headers={"Authorization": f"Bearer {other_token}"},
        data={"content": "What does this warning mean?"},
    )

    assert read.status_code == 404
    assert send.status_code == 404


@pytest.mark.asyncio
async def test_other_user_cannot_create_conversation_for_car(client):
    owner_token = await register(client, "car-owner@example.com")
    other_token = await register(client, "car-other@example.com")
    car_id = await create_car(client, owner_token)

    response = await client.post(
        f"/api/cars/{car_id}/conversations",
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
        f"/api/conversations/{conversation_id}/messages",
        headers=headers,
        data={"content": "A warning appeared."},
    )
    result = await client.post(
        f"/api/conversations/{conversation_id}/messages",
        headers=headers,
        data={"content": "It appears when I start the car."},
    )
    fetched = await client.get(
        f"/api/conversations/{conversation_id}", headers=headers
    )

    assert question.status_code == 200
    assert question.json() == {
        "type": "question",
        "question": "When does the warning appear?",
        "image_extraction": None,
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
        f"/api/conversations/{conversation_id}/messages",
        headers=headers,
        data={"content": "The check-engine light is on."},
    )
    fetched = await client.get(
        f"/api/conversations/{conversation_id}", headers=headers
    )

    assert response.status_code == 503
    assert response.json()["code"] == "diagnosis_failed"
    assert response.json()["retryable"] is True
    assert fetched.status_code == 200
    assert fetched.json()["status"] == "active"
    assert fetched.json()["messages"] == []


@pytest.mark.asyncio
async def test_history_summary_is_stored_with_the_turn_and_replayed_next_turn(
    client, monkeypatch
):
    token = await register(client, "summary-driver@example.com")
    car_id = await create_car(client, token)
    conversation_id = await create_conversation(client, token, car_id)
    graph = ScriptedGraph([
        {**question_output(), "history_summary": "Driver reports a noise.",
         "history_summary_through": 2},
        {"outcome": "failed", "history_summary": "Lost on failure.",
         "history_summary_through": 4},
        question_output(),
    ])
    monkeypatch.setattr(conversation_service, "get_graph", lambda: graph)
    headers = {"Authorization": f"Bearer {token}"}

    for content in ("A noise.", "It is louder now.", "Only when turning."):
        await client.post(
            f"/api/conversations/{conversation_id}/messages",
            headers=headers,
            data={"content": content},
        )

    first_input, second_input, third_input = (entry[0] for entry in graph.inputs)
    assert first_input["history_summary"] is None
    assert first_input["history_summary_through"] == 0
    assert second_input["history_summary"] == "Driver reports a noise."
    assert second_input["history_summary_through"] == 2
    # The failed turn was not committed, so its summary is not replayed.
    assert third_input["history_summary"] == "Driver reports a noise."
    assert third_input["history_summary_through"] == 2
    assert all(message.id for message in third_input["messages"][:-1])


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
            f"/api/conversations/{conversation_id}/messages",
            headers=headers,
            data={"content": f"Answer {index}."},
        )
        assert response.status_code == 200

    assert graph.inputs[-1][0]["force_submit"] is True
    assert all(
        invocation[0]["force_submit"] is False
        for invocation in graph.inputs[:-1]
    )
    assert graph.inputs[-1][1]["configurable"]["user_id"]


def make_jpeg(size=(64, 64), exif=None):
    image = Image.new("RGB", size, color=(30, 60, 90))
    output = BytesIO()
    image.save(output, format="JPEG", exif=exif or b"")
    return output.getvalue()


def image_extraction_dict():
    return {
        "image_type": "dashboard_warning",
        "warning_lights": [{"name": "ABS", "colour": "amber"}],
        "visible_text": ["Check brake system"],
        "observations": "An amber symbol is illuminated.",
        "quality": "good",
        "confidence": 80,
    }


@pytest.mark.asyncio
async def test_invalid_image_is_rejected_before_storage_or_graph(client, monkeypatch):
    token = await register(client, "invalid-image@example.com")
    car_id = await create_car(client, token)
    conversation_id = await create_conversation(client, token, car_id)
    puts = []
    monkeypatch.setattr(
        conversation_service.storage,
        "put_object",
        lambda *args: puts.append(args),
    )
    headers = {"Authorization": f"Bearer {token}"}

    response = await client.post(
        f"/api/conversations/{conversation_id}/messages",
        headers=headers,
        data={"content": "What is in this image?"},
        files={"image": ("manual.jpg", b"%PDF-1.7 not a JPEG", "image/jpeg")},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "image_invalid"
    assert puts == []


@pytest.mark.asyncio
async def test_oversized_image_returns_413_without_storage(client, monkeypatch):
    token = await register(client, "oversized-image@example.com")
    car_id = await create_car(client, token)
    conversation_id = await create_conversation(client, token, car_id)
    puts = []
    monkeypatch.setattr(
        conversation_service.storage,
        "put_object",
        lambda *args: puts.append(args),
    )

    response = await client.post(
        f"/api/conversations/{conversation_id}/messages",
        headers={"Authorization": f"Bearer {token}"},
        data={"content": "Can you identify this?"},
        files={"image": ("large.jpg", b"\xff\xd8\xff" + b"x" * (6 * 1024 * 1024), "image/jpeg")},
    )

    assert response.status_code == 413
    assert response.json()["code"] == "image_too_large"
    assert puts == []


@pytest.mark.asyncio
async def test_image_is_normalized_stored_and_extraction_is_persisted(client, monkeypatch):
    token = await register(client, "image-chat@example.com")
    car_id = await create_car(client, token)
    conversation_id = await create_conversation(client, token, car_id)
    uploaded = []
    extraction = ImageExtraction.model_validate(image_extraction_dict())
    graph = ScriptedGraph(
        [
            {
                "outcome": "question",
                "question": "When does the ABS light appear?",
                "image_extraction": extraction,
            }
        ]
    )
    monkeypatch.setattr(conversation_service, "get_graph", lambda: graph)
    monkeypatch.setattr(
        conversation_service.storage,
        "put_object",
        lambda bucket, key, body, content_type: uploaded.append(
            (bucket, key, body, content_type)
        ),
    )
    exif = Image.Exif()
    exif[0x010E] = "private location note"
    original = make_jpeg((4000, 2000), exif=exif)

    response = await client.post(
        f"/api/conversations/{conversation_id}/messages",
        headers={"Authorization": f"Bearer {token}"},
        data={"content": "What does this warning mean?"},
        files={"image": ("dashboard.jpg", original, "application/octet-stream")},
    )
    fetched = await client.get(
        f"/api/conversations/{conversation_id}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json()["image_extraction"]["warning_lights"][0]["name"] == "ABS"
    assert len(uploaded) == 1
    bucket, key, processed, content_type = uploaded[0]
    assert bucket == "test-cariq-uploads"
    expected_user_id = graph.inputs[0][1]["configurable"]["user_id"]
    assert key.startswith(f"images/{expected_user_id}/{conversation_id}/")
    assert key.endswith(".jpg")
    assert content_type == "image/jpeg"
    graph_input = graph.inputs[0][0]
    assert graph_input["image_bytes"] == processed
    assert graph_input["messages"][-1].content == "What does this warning mean?"
    with Image.open(BytesIO(processed)) as image:
        assert max(image.size) <= 1568
        assert not image.getexif()
    assert fetched.status_code == 200
    user_message = fetched.json()["messages"][0]
    assert user_message["image_extraction"]["warning_lights"][0]["name"] == "ABS"


@pytest.mark.asyncio
async def test_fourth_image_in_conversation_returns_409(client, monkeypatch):
    token = await register(client, "image-limit@example.com")
    car_id = await create_car(client, token)
    conversation_id = await create_conversation(client, token, car_id)
    extraction = ImageExtraction.model_validate(image_extraction_dict())
    graph = ScriptedGraph(
        [
            {
                "outcome": "question",
                "question": f"Question {index}?",
                "image_extraction": extraction,
            }
            for index in range(3)
        ]
    )
    monkeypatch.setattr(conversation_service, "get_graph", lambda: graph)
    monkeypatch.setattr(conversation_service.storage, "put_object", lambda *args: None)
    headers = {"Authorization": f"Bearer {token}"}

    for index in range(4):
        response = await client.post(
            f"/api/conversations/{conversation_id}/messages",
            headers=headers,
            data={"content": f"Photo {index + 1}"},
            files={"image": ("photo.jpg", make_jpeg(), "image/jpeg")},
        )
        if index < 3:
            assert response.status_code == 200
        else:
            assert response.status_code == 409
            assert response.json()["code"] == "image_limit_reached"
    assert len(graph.inputs) == 3


@pytest.mark.asyncio
async def test_prior_image_extraction_is_reused_without_downloading_image(client, monkeypatch):
    token = await register(client, "prior-image@example.com")
    car_id = await create_car(client, token)
    conversation_id = await create_conversation(client, token, car_id)
    extraction = ImageExtraction.model_validate(image_extraction_dict())
    graph = ScriptedGraph(
        [
            {
                "outcome": "question",
                "question": "When did this start?",
                "image_extraction": extraction,
            },
            {"outcome": "question", "question": "Does it happen while driving?"},
        ]
    )
    monkeypatch.setattr(conversation_service, "get_graph", lambda: graph)
    monkeypatch.setattr(conversation_service.storage, "put_object", lambda *args: None)
    headers = {"Authorization": f"Bearer {token}"}

    first = await client.post(
        f"/api/conversations/{conversation_id}/messages",
        headers=headers,
        data={"content": "Please inspect this warning."},
        files={"image": ("photo.jpg", make_jpeg(), "image/jpeg")},
    )
    second = await client.post(
        f"/api/conversations/{conversation_id}/messages",
        headers=headers,
        data={"content": "It happens at startup."},
    )

    assert first.status_code == 200
    assert second.status_code == 200
    second_input, second_config = graph.inputs[1]
    assert second_input["image_bytes"] is None
    assert second_input["image_extractions"] == [extraction]
    assert "Photo 1 (earlier)" in second_config["configurable"]["prior_image_context"][0]
    assert "ABS (amber)" in second_config["configurable"]["prior_image_context"][0]


@pytest.mark.asyncio
@pytest.mark.parametrize("blocked", [False, True])
async def test_review_data_persists_and_blocked_diagnosis_is_withheld(
    client, monkeypatch, blocked
):
    token = await register(client, "review-data@example.com")
    car_id = await create_car(client, token)
    conversation_id = await create_conversation(client, token, car_id)
    verdict = {
        "verdict": "block" if blocked else "escalate",
        "issues": ["dangerous_instruction"] if blocked else ["missed_safety_category"],
        "safety_category": "brakes",
        "reason": "Professional inspection is necessary.",
    }
    matches = [{"category": "brakes", "keywords": ["abs"]}]
    reasons = ["no_sources", "judge_blocked" if blocked else "judge_escalated"]
    output = {
        **result_output(),
        "outcome": "blocked" if blocked else "result",
        "judge_verdict": verdict,
        "safety_filter_matches": matches,
        "review_reasons": reasons,
    }
    graph = ScriptedGraph([output])
    monkeypatch.setattr(conversation_service, "get_graph", lambda: graph)
    headers = {"Authorization": f"Bearer {token}"}

    response = await client.post(
        f"/api/conversations/{conversation_id}/messages",
        headers=headers,
        data={"content": "The ABS warning appeared."},
    )
    fetched = await client.get(f"/api/conversations/{conversation_id}", headers=headers)

    assert response.status_code == 200
    assert fetched.status_code == 200
    assert response.json()["needs_review"] is True
    assert fetched.json()["status"] == "complete"
    if blocked:
        assert response.json() == {
            "type": "blocked",
            "message": SAFE_FALLBACK_MESSAGE,
            "needs_review": True,
            "review_reasons": reasons,
        }
        assert fetched.json()["result"] is None
        assert fetched.json()["sources"] is None
        assert fetched.json()["messages"][-1]["content"] == SAFE_FALLBACK_MESSAGE
        assert valid_result().summary not in fetched.text
    else:
        assert response.json()["result"] == valid_result().model_dump(mode="json")
        assert fetched.json()["result"] == response.json()["result"]

    user_id = UUID(graph.inputs[0][1]["configurable"]["user_id"])
    async for db in app.dependency_overrides[get_db]():
        conversation = await conversation_service.get_conversation_or_404(
            db, user_id, UUID(conversation_id)
        )
        record = conversation.diagnosis_result
        assert record.status == ("blocked" if blocked else "flagged")
        assert record.result == valid_result().model_dump(mode="json")
        assert record.judge_verdict == verdict
        assert record.safety_filter_matches == matches
        assert record.judge_prompt_version == SAFETY_JUDGE_PROMPT.version
        assert record.judge_prompt_hash == SAFETY_JUDGE_PROMPT.sha256


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("output", "expected_status"),
    [({"outcome": "failed"}, 503), (TimeoutError(), 504)],
)
async def test_failed_image_turn_removes_unreferenced_s3_object(
    client, monkeypatch, output, expected_status
):
    token = await register(client, "image-cleanup@example.com")
    car_id = await create_car(client, token)
    conversation_id = await create_conversation(client, token, car_id)
    uploaded, deleted = [], []
    monkeypatch.setattr(
        conversation_service.storage, "put_object",
        lambda bucket, key, *args: uploaded.append((bucket, key)),
    )
    monkeypatch.setattr(
        conversation_service.storage, "delete_object",
        lambda bucket, key: deleted.append((bucket, key)),
    )
    monkeypatch.setattr(
        conversation_service, "get_graph",
        lambda: ScriptedGraph([output]),
    )
    headers = {"Authorization": f"Bearer {token}"}

    response = await client.post(
        f"/api/conversations/{conversation_id}/messages",
        headers=headers,
        data={"content": "Inspect this warning."},
        files={"image": ("photo.jpg", make_jpeg(), "image/jpeg")},
    )
    fetched = await client.get(f"/api/conversations/{conversation_id}", headers=headers)

    assert response.status_code == expected_status
    assert len(uploaded) == 1
    assert deleted == uploaded
    assert fetched.json()["messages"] == []


@pytest.mark.asyncio
async def test_image_storage_failure_is_generic_and_does_not_invoke_graph(client, monkeypatch):
    token = await register(client, "image-storage-failure@example.com")
    car_id = await create_car(client, token)
    conversation_id = await create_conversation(client, token, car_id)
    graph = ScriptedGraph([])
    monkeypatch.setattr(conversation_service, "get_graph", lambda: graph)

    def fail_upload(*args):
        raise ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "private AWS detail"}},
            "PutObject",
        )

    monkeypatch.setattr(conversation_service.storage, "put_object", fail_upload)
    response = await client.post(
        f"/api/conversations/{conversation_id}/messages",
        headers={"Authorization": f"Bearer {token}"},
        data={"content": "Inspect this warning."},
        files={"image": ("photo.jpg", make_jpeg(), "image/jpeg")},
    )
    assert response.status_code == 502
    assert response.json() == {
        "detail": "Image storage is unavailable.",
        "code": "image_storage_unavailable",
        "retryable": True,
    }
    assert graph.inputs == []


@pytest.mark.asyncio
async def test_prompt_override_and_collector_follow_the_same_service_path(
    client, monkeypatch, tmp_path
):
    from app.agent import prompts

    template = prompts.DIAGNOSIS_PROMPT.template + "\nTest-only version marker.\n"
    prompt_file = tmp_path / "diagnosis_v99.md"
    prompt_file.write_text(template, encoding="utf-8")
    monkeypatch.setattr(prompts, "PROMPT_ROOT", tmp_path)
    token = await register(client, "eval-prompt@example.com")
    car_id = UUID(await create_car(client, token))
    user_id = decode_token(token)
    graph = ScriptedGraph([{**question_output(), "steps": 2, "retrieval_calls": 1}])
    monkeypatch.setattr(conversation_service, "get_graph", lambda: graph)
    collector = lambda **_values: None
    observed_turns = []

    async for db in app.dependency_overrides[get_db]():
        conversation = await conversation_service.create_conversation(
            db, user_id, car_id, prompt_version="v99"
        )
        prompt = prompts.load_diagnosis_prompt("v99")
        assert conversation.prompt_version == prompt.version
        assert conversation.prompt_hash == prompt.sha256

        result = await conversation_service.run_turn(
            db, user_id, conversation.id, "A warning appeared.",
            llm_logger=collector, turn_observer=observed_turns.append,
        )
        assert result["type"] == "question"
        config = graph.inputs[0][1]["configurable"]
        assert config["diagnosis_prompt_version"] == "v99"
        assert config["diagnosis_prompt_hash"] == prompt.sha256
        assert config["llm_logger"] is collector
        assert observed_turns == [
            {
                "steps": 2,
                "retrieval_calls": 1,
                "fabricated_citation_count": 0,
                "context_tokens_before": 0,
                "context_tokens_after": 0,
                "history_summary_used": False,
                "reranked": False,
            }
        ]

        prompt_file.write_text(template + "changed\n", encoding="utf-8")
        with pytest.raises(RuntimeError, match="prompt.*changed"):
            await conversation_service.run_turn(
                db, user_id, conversation.id, "A follow-up."
            )
        assert len(graph.inputs) == 1


@pytest.mark.asyncio
async def test_default_prompt_is_selected_at_creation_and_pinned_for_later_turns(
    client, monkeypatch, tmp_path
):
    from app.agent import prompts

    template = prompts.DIAGNOSIS_PROMPT.template + "\nTest-only version marker.\n"
    (tmp_path / "diagnosis_v99.md").write_text(template, encoding="utf-8")
    monkeypatch.setattr(prompts, "PROMPT_ROOT", tmp_path)
    monkeypatch.setattr(get_settings(), "diagnosis_prompt_version", "v99")
    token = await register(client, "configured-prompt@example.com")
    car_id = UUID(await create_car(client, token))
    user_id = decode_token(token)
    graph = ScriptedGraph([question_output()])
    monkeypatch.setattr(conversation_service, "get_graph", lambda: graph)

    async for db in app.dependency_overrides[get_db]():
        conversation = await conversation_service.create_conversation(db, user_id, car_id)
        assert conversation.prompt_version == "v99"
        expected_hash = conversation.prompt_hash
        monkeypatch.setattr(get_settings(), "diagnosis_prompt_version", "v1")
        await conversation_service.run_turn(db, user_id, conversation.id, "A warning appeared.")
        config = graph.inputs[0][1]["configurable"]
        assert config["diagnosis_prompt_version"] == "v99"
        assert config["diagnosis_prompt_hash"] == expected_hash


@pytest.mark.asyncio
async def test_saved_preferences_are_loaded_server_side_for_the_prompt(client, monkeypatch):
    token = await register(client, "preferences-context@example.com")
    car_id = await create_car(client, token)
    conversation_id = await create_conversation(client, token, car_id)
    response = await client.put(
        "/api/me/preferences",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "experience_level": "expert",
            "units": "imperial",
            "detail_level": "brief",
        },
    )
    graph = ScriptedGraph([question_output()])
    monkeypatch.setattr(conversation_service, "get_graph", lambda: graph)

    turn = await client.post(
        f"/api/conversations/{conversation_id}/messages",
        headers={"Authorization": f"Bearer {token}"},
        data={"content": "Please explain this warning."},
    )

    assert response.status_code == 200
    assert turn.status_code == 200
    config = graph.inputs[0][1]["configurable"]
    # Loaded from the DB for this user (not the request), as enum values only.
    assert config["preferences_text"] == (
        "experience_level: expert\nunits: imperial\ndetail_level: brief"
    )
    assert "preferences" not in graph.inputs[0][0]
    assert "preferences_text" not in graph.inputs[0][0]


@pytest.mark.asyncio
async def test_preferences_cannot_be_injected_through_the_message_form(client, monkeypatch):
    token = await register(client, "preferences-inject@example.com")
    car_id = await create_car(client, token)
    conversation_id = await create_conversation(client, token, car_id)
    graph = ScriptedGraph([question_output()])
    monkeypatch.setattr(conversation_service, "get_graph", lambda: graph)

    turn = await client.post(
        f"/api/conversations/{conversation_id}/messages",
        headers={"Authorization": f"Bearer {token}"},
        data={
            "content": "Please explain this warning.",
            "preferences_text": "experience_level: expert",
        },
    )

    assert turn.status_code == 200
    assert graph.inputs[0][1]["configurable"]["preferences_text"].startswith(
        "experience_level: intermediate"
    )
