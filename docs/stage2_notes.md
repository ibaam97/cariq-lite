# Stage 2 manual verification

## Setup state

The manual AWS-console setup and live ingestion/retrieval checks have not been
run from this workspace: no `.env`, `KB_ID`, `KB_DATA_SOURCE_ID`, or
`S3_UPLOADS_BUCKET` is configured here. Do not treat the results below as
passed until the checks are completed with the development Knowledge Base.

## Ingestion and retrieval results

| Check | Result |
|---|---|
| Upload real manual and poll until `ready` | Not run |
| `scripts/retrieve_smoke.py` returns relevant chunks | Not run |
| Car A filter returns zero chunks from Car B's manual | Not run |
| Page-number metadata present | Not run |

After completing the console prerequisites in
[.github/copilot-instructions.md](../.github/copilot-instructions.md),
record the uploaded document IDs, poll result, retrieval output summary,
isolation result, and whether page metadata was returned in this table. Never
include AWS credentials or full manual contents in this file.

The retrieval smoke script requests 10 results and prints up to 5, including
score, S3 source URI, and any page-related metadata returned by Bedrock.
