import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core.config import get_settings


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Retrieve and print manual chunks scoped to one car."
    )
    parser.add_argument("--car-id", required=True, help="Car UUID metadata value")
    parser.add_argument("--query", required=True, help="Question to retrieve against")
    args = parser.parse_args()

    settings = get_settings()
    if not settings.kb_id:
        parser.error("KB_ID must be configured")

    from app.core.aws import aws_session

    client = aws_session.client("bedrock-agent-runtime")
    response = client.retrieve(
        knowledgeBaseId=settings.kb_id,
        retrievalQuery={"text": args.query},
        retrievalConfiguration={
            "vectorSearchConfiguration": {
                "numberOfResults": 10,
                "filter": {"equals": {"key": "car_id", "value": args.car_id}},
            }
        },
    )

    for index, result in enumerate(response.get("retrievalResults", [])[:5], start=1):
        location = result.get("location", {}).get("s3Location", {})
        metadata = result.get("metadata", {})
        page_metadata = {
            key: value for key, value in metadata.items() if "page" in key.lower()
        }
        print(f"[{index}] score={result.get('score')}")
        print(f"source_uri={location.get('uri', 'unknown')}")
        if page_metadata:
            print(f"page_metadata={json.dumps(page_metadata, sort_keys=True)}")
        print(result.get("content", {}).get("text", ""))
        print()


if __name__ == "__main__":
    main()
