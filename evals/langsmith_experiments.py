"""Publish the synthetic diagnosis cases and harness scores as experiments."""

import json
import os
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

DATASET_NAME = "cariq-lite-diagnosis-cases"


def publish(payload: dict, *, client=None) -> None:
    if not os.environ.get("LANGSMITH_API_KEY"):
        return
    if not payload.get("complete"):
        raise ValueError("Only complete evaluation runs can be published.")
    records = [record for record in payload["cases"] if record["suite"] == "diagnosis"]
    if not records:
        raise ValueError("The evaluation run contains no diagnosis cases.")
    if client is None:
        from langsmith import Client

        client = Client(auto_batch_tracing=False)

    if client.has_dataset(dataset_name=DATASET_NAME):
        dataset = client.read_dataset(dataset_name=DATASET_NAME)
    else:
        dataset = client.create_dataset(
            dataset_name=DATASET_NAME,
            description="Synthetic CarIQ Lite diagnosis evaluation cases.",
        )
    existing = {
        example.inputs["case_id"]: example
        for example in client.list_examples(dataset_id=dataset.id)
    }
    new_examples = []
    example_ids = {}
    for record in records:
        case = record["case"]
        inputs = {"case_id": record["id"], "suite": record["suite"], "group": record["group"]}
        if record["suite"] == "diagnosis":
            inputs["turns"] = case["turns"]
        else:
            inputs.update(
                user_messages=case["user_messages"],
                image_extraction=case.get("image_extraction"),
                result=case["result"],
            )
        outputs = {"expect": case["expect"]}
        example = existing.get(record["id"])
        if example is not None:
            if example.inputs != inputs or example.outputs != outputs:
                raise ValueError(f"Dataset case {record['id']} differs from this run.")
            example_ids[record["id"]] = example.id
        else:
            example_id = uuid5(NAMESPACE_URL, f"{dataset.id}/{record['id']}")
            example_ids[record["id"]] = example_id
            new_examples.append(
                {"id": example_id, "inputs": inputs, "reference_outputs": outputs}
            )
    if new_examples:
        client.create_examples(dataset_id=dataset.id, examples=new_examples)

    prompt_version = payload["diagnosis_prompt_version"]
    experiment_name = f"cariq-diagnosis-{prompt_version}-{uuid4().hex[:12]}"
    project = client.create_project(
        project_name=experiment_name,
        reference_dataset_id=dataset.id,
        metadata={"prompt_version": prompt_version, "prompt_hash": payload["diagnosis_prompt_hash"]},
    )
    runs = []
    for record in records:
        run_id = uuid4()
        outputs = {
            "passed": record["passed"],
            "schema_valid": record["schema_valid"],
        }
        if record["suite"] == "diagnosis":
            outputs["outcome"] = record.get("outcome")
        else:
            outputs["action"] = record.get("action")
        client.create_run(
            id=run_id,
            name=record["id"],
            run_type="chain",
            project_name=experiment_name,
            reference_example_id=example_ids[record["id"]],
            inputs={"case_id": record["id"]},
            outputs=outputs,
            end_time=payload["finished_at_utc"],
        )
        runs.append((run_id, record))
    client.flush()
    for run_id, record in runs:
        for assertion in record["assertions"]:
            client.create_feedback(
                run_id=run_id,
                key=assertion["name"],
                score=int(assertion["passed"]),
                stop_after_attempt=1,
                session_id=project.id,
            )
    client.flush()


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_files", nargs="+", type=Path)
    args = parser.parse_args()
    _load_langsmith_env()
    if not os.environ.get("LANGSMITH_API_KEY"):
        return
    for path in args.run_files:
        publish(json.loads(path.read_text(encoding="utf-8")))


def _load_langsmith_env() -> None:
    from dotenv import dotenv_values

    values = dotenv_values(Path(__file__).resolve().parents[1] / ".env")
    for key in ("LANGSMITH_API_KEY", "LANGSMITH_ENDPOINT"):
        if not os.environ.get(key) and values.get(key):
            os.environ[key] = values[key]


if __name__ == "__main__":
    main()
