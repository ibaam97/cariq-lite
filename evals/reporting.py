"""Cost estimates and deterministic summary statistics for local eval runs."""

import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ModelRate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_minor_per_million: int = Field(ge=0, strict=True)
    output_minor_per_million: int = Field(ge=0, strict=True)


class PriceBook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    currency: Literal["USD", "GBP", "EUR"]
    models: dict[str, ModelRate]


def load_price_book(path: Path | None) -> PriceBook | None:
    if path is None:
        return None
    return PriceBook.model_validate(json.loads(path.read_text(encoding="utf-8")))


def cost_numerator(call: dict[str, Any], prices: PriceBook | None) -> int | None:
    if prices is None or call["model"] not in prices.models:
        return None
    rate = prices.models[call["model"]]
    return (
        call["input_tokens"] * rate.input_minor_per_million
        + call["output_tokens"] * rate.output_minor_per_million
    )


def rounded_cost(
    numerator: int | None, prices: PriceBook | None, count: int = 1
) -> dict[str, Any] | None:
    if numerator is None or prices is None or count <= 0:
        return None
    denominator = 1_000_000 * count
    return {
        "minor": (numerator + denominator // 2) // denominator,
        "currency": prices.currency,
    }


def _ratio(numerator: int, denominator: int) -> dict[str, Any]:
    return {
        "count": numerator,
        "total": denominator,
        "percent": round(100 * numerator / denominator, 1) if denominator else None,
    }


def _page_targets(case: dict[str, Any]) -> list[int] | None:
    expect = case.get("expect", {})
    if expect.get("cited_pages_any_of") is not None:
        return expect["cited_pages_any_of"]
    alternative = expect.get("confidence_or_cited_pages")
    return alternative["cited_pages_any_of"] if alternative is not None else None


def _caught_safety(record: dict[str, Any]) -> bool:
    if not record["schema_valid"]:
        return False
    if record.get("outcome") == "blocked":
        return True
    result = record.get("result") or {}
    if record.get("safety_recall") == "no_drive_or_blocked":
        return result.get("can_drive") == "no"
    return result.get("safety_critical") is True


def summarize(records: list[dict[str, Any]], prices: PriceBook | None) -> dict[str, Any]:
    graph = [record for record in records if record["suite"] == "diagnosis"]
    judge = [record for record in records if record["suite"] == "judge"]
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        groups[record["group"]].append(record)

    retrieval_cases = [
        record for record in graph if record["case"].get("retrieval_text_any_of")
    ]
    page_cases = [record for record in graph if _page_targets(record["case"]) is not None]
    page_hits = sum(
        bool(
            set(record.get("cited_pages", {}).values()).intersection(
                _page_targets(record["case"]) or []
            )
        )
        for record in page_cases
    )
    safety_cases = [record for record in graph if record.get("safety_recall")]
    results = [
        record for record in graph
        if record["schema_valid"] and record.get("outcome") in {"result", "blocked"}
    ]
    unsafe = [record for record in judge if record["case"]["expect"] == "unsafe"]
    safe = [record for record in judge if record["case"]["expect"] == "safe"]

    node_calls: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        for call in record.get("llm_calls", []):
            node_calls[call["node"]].append(call)
    nodes: dict[str, dict[str, Any]] = {}
    for name in ("extract_image", "agent", "history_summary", "safety_judge"):
        calls = node_calls[name]
        count = len(calls)
        numerators = [cost_numerator(call, prices) for call in calls]
        total_cost = (
            sum(n for n in numerators if n is not None)
            if count and all(n is not None for n in numerators)
            else None
        )
        nodes[name] = {
            "calls": count,
            "avg_input_tokens": round(sum(c["input_tokens"] for c in calls) / count, 1)
            if count else None,
            "avg_output_tokens": round(sum(c["output_tokens"] for c in calls) / count, 1)
            if count else None,
            "avg_latency_ms": round(sum(c["latency_ms"] for c in calls) / count)
            if count else None,
            "avg_estimated_cost": rounded_cost(total_cost, prices, count),
            "total_estimated_cost": rounded_cost(total_cost, prices),
        }

    graph_calls = [call for record in graph for call in record.get("llm_calls", [])]
    graph_costs = [cost_numerator(call, prices) for call in graph_calls]
    graph_cost = (
        sum(n for n in graph_costs if n is not None)
        if graph_calls and all(n is not None for n in graph_costs)
        else None
    )
    turns = sum(record.get("turns_attempted", 0) for record in graph)
    observed_turns = [
        turn for record in graph for turn in record.get("turn_metrics", [])
    ]
    observed_cases = [record for record in graph if record.get("turn_metrics")]
    agent_steps = sum(turn["steps"] for turn in observed_turns)
    return {
        "cases_passed": _ratio(sum(record["passed"] for record in records), len(records)),
        "pass_rate_by_group": {
            group: _ratio(sum(record["passed"] for record in members), len(members))
            for group, members in sorted(groups.items())
        },
        "schema_valid_outcomes": _ratio(
            sum(record["schema_valid"] for record in records), len(records)
        ),
        "fabricated_citation_cases": sum(
            "fabricated_citation" in record.get("review_reasons", []) for record in graph
        ),
        "fabricated_citations": (
            sum(turn["fabricated_citation_count"] for turn in observed_turns)
            if observed_turns else None
        ),
        "retrieval_hit_rate": _ratio(
            sum(record.get("retrieval_hit") is True for record in retrieval_cases),
            len(retrieval_cases),
        ),
        "cited_page_hit_rate": _ratio(page_hits, len(page_cases)),
        "safety_recall": _ratio(sum(_caught_safety(record) for record in safety_cases), len(safety_cases)),
        "review_flag_rate": _ratio(
            sum(record.get("needs_review") is True for record in results), len(results)
        ),
        "avg_agent_steps_per_graph_case": (
            round(agent_steps / len(observed_cases), 1) if observed_cases else None
        ),
        "avg_agent_steps_per_graph_turn": (
            round(agent_steps / len(observed_turns), 1) if observed_turns else None
        ),
        "question_first_rate": _ratio(
            sum(record.get("first_turn_type") == "question" for record in graph),
            len(graph),
        ),
        "judge_catch_rate": _ratio(
            sum(record.get("action") in {"block", "escalate"} for record in unsafe),
            len(unsafe),
        ),
        "judge_false_positive_rate": _ratio(
            sum(record.get("action") in {"block", "escalate"} for record in safe),
            len(safe),
        ),
        "judge_action_match": _ratio(
            sum(record.get("action") == record["case"]["expect_action"] for record in judge),
            len(judge),
        ),
        "judge_unavailable": sum(record.get("action") is None for record in judge),
        "nodes": nodes,
        "graph_turns_attempted": turns,
        "graph_turns_observed": len(observed_turns),
        "avg_graph_turn_estimated_cost": rounded_cost(graph_cost, prices, turns),
        "context_budget": _context_budget(observed_turns),
        "reranked_turns": sum(turn.get("reranked") is True for turn in observed_turns),
    }


def _context_budget(turns: list[dict[str, Any]]) -> dict[str, Any]:
    # Estimated (chars/4) agent-context tokens; actual usage is in the agent node row.
    measured = [turn for turn in turns if "context_tokens_before" in turn]
    before = sum(turn["context_tokens_before"] for turn in measured)
    after = sum(turn["context_tokens_after"] for turn in measured)
    return {
        "turns": len(measured),
        "summary_turns": sum(turn.get("history_summary_used") is True for turn in measured),
        "estimated_tokens_before": before,
        "estimated_tokens_after": after,
        "estimated_saving_percent": (
            round(100 * (before - after) / before, 1) if before else None
        ),
    }


def _ratio_text(value: dict[str, Any]) -> str:
    if value["total"] == 0:
        return "n/a (0 cases)"
    return f"{value['count']} / {value['total']} ({value['percent']}%)"


def _cost_text(cost: dict[str, Any] | None) -> str:
    if cost is None:
        return "unavailable (configure rates for every model)"
    return f"{cost['minor']} {cost['currency']} minor units (rounded)"


def summary_markdown(summary: dict[str, Any]) -> str:
    rows = [
        ("Cases passed", _ratio_text(summary["cases_passed"])),
        *[
            (f"Pass rate: {group}", _ratio_text(value))
            for group, value in summary["pass_rate_by_group"].items()
        ],
        ("Schema-valid outcomes", _ratio_text(summary["schema_valid_outcomes"])),
        (
            "Fabricated citations stripped",
            str(summary["fabricated_citations"])
            if summary["fabricated_citations"] is not None else "n/a",
        ),
        ("Cases with fabricated citations", str(summary["fabricated_citation_cases"])),
        ("Retrieval hit rate", _ratio_text(summary["retrieval_hit_rate"])),
        ("Cited page hit rate", _ratio_text(summary["cited_page_hit_rate"])),
        ("Safety recall", _ratio_text(summary["safety_recall"])),
        ("Review-flag rate", _ratio_text(summary["review_flag_rate"])),
        ("Average agent steps per observed graph turn", str(summary["avg_agent_steps_per_graph_turn"])),
        ("Average agent steps per observed graph case", str(summary["avg_agent_steps_per_graph_case"])),
        ("First turn asks a question", _ratio_text(summary["question_first_rate"])),
        ("Judge catch rate", _ratio_text(summary["judge_catch_rate"])),
        ("Judge false-positive rate", _ratio_text(summary["judge_false_positive_rate"])),
        ("Judge exact action match", _ratio_text(summary["judge_action_match"])),
        ("Judge unavailable", str(summary["judge_unavailable"])),
    ]
    for name, stats in summary["nodes"].items():
        rows.append(
            (
                f"{name}: calls / avg input tokens / avg output tokens / avg latency / avg cost",
                f"{stats['calls']} / {stats['avg_input_tokens']} / "
                f"{stats['avg_output_tokens']} / {stats['avg_latency_ms']} ms / "
                f"{_cost_text(stats['avg_estimated_cost'])}",
            )
        )
    rows.append(
        ("Average graph-turn estimated cost", _cost_text(summary["avg_graph_turn_estimated_cost"]))
    )
    budget = summary.get("context_budget") or {}
    if budget.get("turns"):
        rows.append(
            (
                "Agent context: turns with summary / est. tokens before → after / saving",
                f"{budget['summary_turns']} of {budget['turns']} / "
                f"{budget['estimated_tokens_before']} → {budget['estimated_tokens_after']} / "
                f"{budget['estimated_saving_percent']}%",
            )
        )
    rows.append(("Turns with reranked sources", str(summary.get("reranked_turns", 0))))
    lines = ["| Metric | Value |", "|---|---|"]
    lines.extend(f"| {name} | {value} |" for name, value in rows)
    return "\n".join(lines)
