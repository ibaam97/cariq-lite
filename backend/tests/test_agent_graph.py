from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agent.graph import build_graph
from app.agent.retrieval import SourceChunk


def diagnosis_args(*, sources=None, missing_info=None, confidence=55):
    return {
        "summary": "The symptom needs further inspection.",
        "likely_causes": [
            {
                "title": "Loose electrical connection",
                "likelihood": "medium",
                "explanation": "The symptom can occur when a connector is loose.",
            }
        ],
        "confidence": confidence,
        "safety_critical": False,
        "safety_category": None,
        "can_drive": "unknown",
        "difficulty": "diy_moderate",
        "diy_cost": None,
        "recommended_next_step": "book_garage",
        "sources": sources or [],
        "missing_info": missing_info or ["A manual passage was not available."],
        "explanation_md": "Have the system inspected before replacing parts.",
    }


class ScriptedChatModel:
    def __init__(self, responses):
        self.responses = list(responses)
        self.tool_choices = []
        self.schemas = []

    def bind_tools(self, schemas, *, tool_choice):
        self.schemas.append(schemas)
        self.tool_choices.append(tool_choice)
        return self

    async def ainvoke(self, messages):
        assert messages[0].type == "system"
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def model_factory(model):
    return lambda: model


async def empty_retriever(query, *, car_id, min_score, user_id):
    return []


def search_call(call_id="search-1", args=None):
    return {
        "name": "search_manual",
        "args": args or {"query": "battery warning light"},
        "id": call_id,
        "type": "tool_call",
    }


def submit_call(call_id="submit-1", args=None):
    return {
        "name": "submit_diagnosis",
        "args": args or diagnosis_args(),
        "id": call_id,
        "type": "tool_call",
    }


def base_config(**values):
    return {
        "configurable": {
            "car_id": str(uuid4()),
            "user_id": str(uuid4()),
            "conversation_id": str(uuid4()),
            "manual_ready": True,
            **values,
        }
    }


@pytest.mark.asyncio
async def test_tool_schemas_have_no_server_owned_identity_fields():
    model = ScriptedChatModel([AIMessage(content="", tool_calls=[submit_call()])])
    graph = build_graph(model_factory(model), empty_retriever)
    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="A dashboard warning appeared.")], "steps": 0},
        config=base_config(),
    )

    assert result["outcome"] == "result"
    assert [schema["function"]["name"] for schema in model.schemas[0]] == [
        "search_manual",
        "ask_user",
        "submit_diagnosis",
    ]
    for schema in model.schemas[0]:
        properties = schema["function"]["parameters"]["properties"]
        assert "car_id" not in properties
        assert "user_id" not in properties
        assert "$defs" not in schema["function"]["parameters"]


@pytest.mark.asyncio
async def test_search_uses_config_car_id_and_ignores_model_car_id():
    target_car = uuid4()
    model = ScriptedChatModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    search_call(
                        args={
                            "query": "battery warning light",
                            "car_id": str(uuid4()),
                        }
                    )
                ],
            ),
            AIMessage(content="", tool_calls=[submit_call(args=diagnosis_args(sources=["S1"]))]),
        ]
    )
    calls = []

    async def retriever(query, *, car_id, min_score, user_id):
        calls.append((query, car_id, user_id))
        return [
            SourceChunk(
                kb_chunk_id="kb-1",
                document_id="doc-1",
                filename="Golf_Manual.pdf",
                page=212,
                text="Battery warning light information.",
                score=0.91,
            )
        ]

    user_id = uuid4()
    graph = build_graph(model_factory(model), retriever)
    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="Battery warning appeared.")], "steps": 0},
        config=base_config(car_id=str(target_car), user_id=str(user_id)),
    )

    assert calls == [("battery warning light", target_car, user_id)]
    assert result["sources"]["S1"].filename == "Golf_Manual.pdf"
    assert result["outcome"] == "result"


@pytest.mark.asyncio
async def test_no_manual_search_returns_explanation_without_calling_retriever():
    model = ScriptedChatModel(
        [
            AIMessage(content="", tool_calls=[search_call()]),
            AIMessage(content="", tool_calls=[submit_call()]),
        ]
    )

    async def unavailable_retriever(*_, **__):
        raise AssertionError("Retriever must not run when no manual is ready.")

    graph = build_graph(model_factory(model), unavailable_retriever)
    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="A dashboard warning appeared.")], "steps": 0},
        config=base_config(manual_ready=False),
    )

    no_manual_message = next(
        message
        for message in result["messages"]
        if isinstance(message, ToolMessage) and "NO_MANUAL" in message.content
    )
    assert no_manual_message.status == "success"
    assert result["outcome"] == "result"
    assert result["review_reasons"] == ["no_sources"]


@pytest.mark.asyncio
async def test_repeated_retrieval_chunk_keeps_one_source_id():
    chunk = SourceChunk(
        kb_chunk_id="kb-same",
        document_id="doc-1",
        filename="Golf_Manual.pdf",
        page=88,
        text="Warning light information.",
        score=0.88,
    )
    model = ScriptedChatModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    search_call("search-a", {"query": "warning light"}),
                    search_call("search-b", {"query": "dashboard warning"}),
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[submit_call(args=diagnosis_args(sources=["S1"]))],
            ),
        ]
    )

    async def retriever(query, *, car_id, min_score, user_id):
        return [chunk]

    graph = build_graph(model_factory(model), retriever)
    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="A dashboard warning appeared.")], "steps": 0},
        config=base_config(),
    )

    assert list(result["sources"]) == ["S1"]
    tool_messages = [
        message
        for message in result["messages"]
        if isinstance(message, ToolMessage)
        and message.tool_call_id in {"search-a", "search-b"}
    ]
    assert all("[S1]" in message.content for message in tool_messages)


@pytest.mark.asyncio
async def test_fifth_agent_call_forces_diagnosis():
    model = ScriptedChatModel(
        [
            AIMessage(content="", tool_calls=[search_call(f"search-{index}")])
            for index in range(1, 5)
        ]
        + [AIMessage(content="", tool_calls=[submit_call()])]
    )
    graph = build_graph(model_factory(model), empty_retriever)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="There is an unusual noise.")], "steps": 0},
        config=base_config(),
    )

    assert len(model.tool_choices) == 5
    assert model.tool_choices[:4] == ["any"] * 4
    assert model.tool_choices[4] == "submit_diagnosis"
    assert result["origin"] == "step_forced"


@pytest.mark.asyncio
async def test_force_submit_uses_turn_forced_origin():
    model = ScriptedChatModel([AIMessage(content="", tool_calls=[submit_call()])])
    graph = build_graph(model_factory(model), empty_retriever)

    result = await graph.ainvoke(
        {
            "messages": [HumanMessage(content="What is this sound?")],
            "steps": 0,
            "force_submit": True,
        },
        config=base_config(),
    )

    assert model.tool_choices == ["submit_diagnosis"]
    assert result["origin"] == "turn_forced"


@pytest.mark.asyncio
async def test_two_tool_calls_receive_matching_tool_messages():
    model = ScriptedChatModel(
        [
            AIMessage(
                content="",
                tool_calls=[search_call("search-a"), search_call("search-b")],
            ),
            AIMessage(content="", tool_calls=[submit_call()]),
        ]
    )
    graph = build_graph(model_factory(model), empty_retriever)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="Check the battery warning.")], "steps": 0},
        config=base_config(),
    )

    tool_messages = [
        message
        for message in result["messages"]
        if isinstance(message, ToolMessage)
        and message.tool_call_id in {"search-a", "search-b"}
    ]
    assert {message.tool_call_id for message in tool_messages} == {
        "search-a",
        "search-b",
    }
    assert len(tool_messages) == 2


@pytest.mark.asyncio
async def test_invalid_result_is_retried_once_then_validates():
    invalid = diagnosis_args()
    del invalid["summary"]
    model = ScriptedChatModel(
        [
            AIMessage(content="", tool_calls=[submit_call("bad", invalid)]),
            AIMessage(content="", tool_calls=[submit_call("good")]),
        ]
    )
    graph = build_graph(model_factory(model), empty_retriever)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="Battery light is on.")], "steps": 0},
        config=base_config(),
    )

    error_message = next(
        message
        for message in result["messages"]
        if isinstance(message, ToolMessage) and message.tool_call_id == "bad"
    )
    assert error_message.status == "error"
    assert "summary" in error_message.content
    assert result["outcome"] == "result"


@pytest.mark.asyncio
async def test_invalid_result_twice_fails():
    invalid = diagnosis_args()
    del invalid["summary"]
    model = ScriptedChatModel(
        [
            AIMessage(content="", tool_calls=[submit_call("bad-1", invalid)]),
            AIMessage(content="", tool_calls=[submit_call("bad-2", invalid)]),
        ]
    )
    graph = build_graph(model_factory(model), empty_retriever)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="Battery light is on.")], "steps": 0},
        config=base_config(),
    )

    assert result["outcome"] == "failed"


@pytest.mark.asyncio
async def test_invalid_forced_final_result_fails_without_exceeding_step_limit():
    invalid = diagnosis_args()
    del invalid["summary"]
    model = ScriptedChatModel(
        [
            AIMessage(content="", tool_calls=[search_call(f"search-{index}")])
            for index in range(1, 5)
        ]
        + [AIMessage(content="", tool_calls=[submit_call("invalid-final", invalid)])]
    )
    graph = build_graph(model_factory(model), empty_retriever)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="A dashboard warning appeared.")], "steps": 0},
        config=base_config(),
    )

    assert len(model.tool_choices) == 5
    assert model.tool_choices[-1] == "submit_diagnosis"
    assert result["outcome"] == "failed"


@pytest.mark.asyncio
async def test_ask_user_is_terminal_question():
    model = ScriptedChatModel(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "ask_user",
                        "args": {"question": "When does the warning appear?"},
                        "id": "question-1",
                        "type": "tool_call",
                    }
                ],
            )
        ]
    )
    graph = build_graph(model_factory(model), empty_retriever)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="A warning appeared.")], "steps": 0},
        config=base_config(),
    )

    assert result["outcome"] == "question"
    assert result["question"] == "When does the warning appear?"


@pytest.mark.asyncio
async def test_llm_call_is_logged_with_prompt_identity_and_usage():
    model = ScriptedChatModel(
        [
            AIMessage(
                content="",
                tool_calls=[submit_call()],
                usage_metadata={
                    "input_tokens": 23,
                    "output_tokens": 7,
                    "total_tokens": 30,
                },
            )
        ]
    )
    logged = []

    async def llm_logger(**values):
        logged.append(values)

    config = base_config()
    config["configurable"]["llm_logger"] = llm_logger
    graph = build_graph(model_factory(model), empty_retriever)

    await graph.ainvoke(
        {"messages": [HumanMessage(content="A dashboard warning appeared.")], "steps": 0},
        config=config,
    )

    assert len(logged) == 1
    assert logged[0]["node"] == "agent"
    assert logged[0]["prompt_version"] == "v1"
    assert len(logged[0]["prompt_hash"]) == 64
    assert logged[0]["input_tokens"] == 23
    assert logged[0]["output_tokens"] == 7
    assert logged[0]["status"] == "success"


@pytest.mark.asyncio
async def test_llm_logging_failure_does_not_break_diagnosis(caplog):
    model = ScriptedChatModel([AIMessage(content="", tool_calls=[submit_call()])])

    def broken_logger(**_):
        raise RuntimeError("telemetry unavailable")

    config = base_config()
    config["configurable"]["llm_logger"] = broken_logger
    graph = build_graph(model_factory(model), empty_retriever)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="A dashboard warning appeared.")], "steps": 0},
        config=config,
    )

    assert result["outcome"] == "result"
    assert "Best-effort LLM call logging failed" in caplog.text


@pytest.mark.asyncio
async def test_failed_llm_call_is_logged_before_error_propagates():
    model = ScriptedChatModel([RuntimeError("model unavailable")])
    logged = []

    def llm_logger(**values):
        logged.append(values)

    config = base_config()
    config["configurable"]["llm_logger"] = llm_logger
    graph = build_graph(model_factory(model), empty_retriever)

    with pytest.raises(RuntimeError, match="model unavailable"):
        await graph.ainvoke(
            {"messages": [HumanMessage(content="A dashboard warning appeared.")], "steps": 0},
            config=config,
        )

    assert len(logged) == 1
    assert logged[0]["status"] == "failed"
