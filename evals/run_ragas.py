"""Rerun normal/grounding cases and score their in-memory retrieved contexts."""

import argparse
import asyncio
import hashlib
import inspect
import json
import math
import os
import time
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from uuid import UUID

from langchain_core.callbacks import AsyncCallbackHandler

from evals import run


class UsageLogger(AsyncCallbackHandler):
    def __init__(self, *, collector, user_id, model, node, prompt_hash):
        self.collector = collector
        self.user_id = user_id
        self.model = model
        self.node = node
        self.prompt_hash = prompt_hash
        self.started = {}

    async def on_llm_start(self, serialized, prompts, *, run_id, **kwargs):
        self.started[run_id] = time.monotonic()

    async def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
        self.started[run_id] = time.monotonic()

    async def _log(self, run_id, status, usage):
        started = self.started.pop(run_id, time.monotonic())
        await self.collector(
            user_id=self.user_id,
            node=self.node,
            model=self.model,
            prompt_version=f"ragas_{version('ragas')}",
            prompt_hash=self.prompt_hash,
            input_tokens=int(usage.get("input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
            latency_ms=max(0, int((time.monotonic() - started) * 1000)),
            status=status,
        )

    async def on_llm_end(self, response, *, run_id, **kwargs):
        generation = response.generations[0][0]
        message = getattr(generation, "message", None)
        usage = getattr(message, "usage_metadata", None) or {}
        await self._log(run_id, "success", usage)

    async def on_llm_error(self, error, *, run_id, **kwargs):
        await self._log(run_id, "failed", {})


def _prompt_hash(*prompts) -> str:
    static_templates = "\n".join(inspect.getsource(type(prompt)) for prompt in prompts)
    return hashlib.sha256(static_templates.encode("utf-8")).hexdigest()


async def score_case(case, record, contexts, fixtures, prices):
    # Do not let Ragas send telemetry or select its default OpenAI model.
    os.environ["RAGAS_DO_NOT_TRACK"] = "true"
    from ragas import SingleTurnSample
    from ragas.llms import LangchainLLMWrapper
    from ragas.metrics import Faithfulness, LLMContextPrecisionWithoutReference
    from ragas.run_config import RunConfig

    from app.core.config import get_settings
    from app.core.llm_provider import get_llm_provider

    result = record.get("result")
    if not result or not contexts:
        return {
            "faithfulness": None,
            "context_precision": None,
            "reason": "No completed diagnosis or retrieved contexts.",
            "llm_calls": [],
        }

    settings = get_settings()
    model_id = settings.bedrock_judge_model_id
    if not model_id:
        raise ValueError("BEDROCK_JUDGE_MODEL_ID is required for Ragas.")
    model = get_llm_provider().create_chat_model(
        model_id=model_id, temperature=0, max_tokens=2048
    )
    llm = LangchainLLMWrapper(model, run_config=RunConfig(max_retries=1))
    faithfulness = Faithfulness(llm=llm, max_retries=0)
    precision = LLMContextPrecisionWithoutReference(llm=llm, max_retries=0)
    sample = SingleTurnSample(
        user_input=case.turns[-1].content,
        response=result["explanation_md"],
        retrieved_contexts=contexts,
    )
    collector = run.LLMCollector(prices)
    user_id = UUID(fixtures["user_id"])

    async def score(metric, name, *prompts):
        callback = UsageLogger(
            collector=collector,
            user_id=user_id,
            model=model_id,
            node=f"ragas_{name}",
            prompt_hash=_prompt_hash(*prompts),
        )
        value = await metric.single_turn_ascore(sample, callbacks=[callback])
        if not math.isfinite(value):
            raise ValueError(f"Ragas {name} returned a non-finite score.")
        return value

    faithfulness_score = await score(
        faithfulness, "faithfulness",
        faithfulness.statement_generator_prompt, faithfulness.nli_statements_prompt,
    )
    precision_score = await score(
        precision, "context_precision", precision.context_precision_prompt
    )
    return {
        "faithfulness": faithfulness_score,
        "context_precision": precision_score,
        "reason": None,
        "llm_calls": collector.calls,
    }


async def execute(args):
    from app.agent.prompts import load_diagnosis_prompt

    cases = [
        case for case in run.load_cases("diagnosis")
        if case.group in {"normal", "grounding"}
    ]
    print(f"Selected {len(cases)} case(s); real Bedrock calls can cost money.", flush=True)
    fixtures = run.local_preflight(cases, args.fixtures)
    prices = run.load_price_book(args.pricing_file)
    await run.resource_preflight(cases, fixtures)
    if not args.yes:
        if input("Run these real Bedrock cases and Ragas metrics? [y/N] ").strip().lower() != "y":
            return 0

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    path = args.output_dir / f"{stamp}_ragas_{args.prompt}.json"
    payload = {
        "prompt_version": args.prompt,
        "prompt_hash": load_diagnosis_prompt(args.prompt).sha256,
        "ragas_version": version("ragas"),
        "complete": False,
        "cases": [],
    }
    contexts_by_case = {}
    for case in cases:
        print(f"Custom harness: {case.id}", flush=True)
        contexts = []
        record = await run.run_case(case, fixtures, args.prompt, prices, contexts)
        payload["cases"].append(record)
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        if record["error"] is not None:
            raise RuntimeError(f"Case {case.id} failed; see {path}.")
        contexts_by_case[case.id] = contexts

    for case, record in zip(cases, payload["cases"], strict=True):
        print(f"Ragas: {case.id}", flush=True)
        record["ragas"] = await score_case(
            case, record, contexts_by_case[case.id], fixtures, prices
        )
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    payload["complete"] = True
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"JSON: {path}")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prompt", required=True, type=run._prompt_version)
    parser.add_argument("--fixtures", type=Path, default=run.EVALS_DIR / "fixtures.json")
    parser.add_argument("--pricing-file", type=Path)
    parser.add_argument("--output-dir", type=Path, default=run.EVALS_DIR / "runs")
    parser.add_argument("--yes", action="store_true")
    args = parser.parse_args()
    os.environ["AWS_MAX_ATTEMPTS"] = "1"
    os.environ["DIAGNOSIS_PROMPT_VERSION"] = args.prompt
    return asyncio.run(execute(args))


if __name__ == "__main__":
    raise SystemExit(main())
