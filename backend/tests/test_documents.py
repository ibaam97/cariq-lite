import json
from io import BytesIO
from datetime import date

import pytest
from botocore.exceptions import ClientError
from httpx import AsyncClient
from pypdf import PdfWriter

from app.core.security import decode_token
from app.services import documents, kb, storage
from app.services.documents import MAX_PDF_BYTES, SCANNED_PDF_DETAIL


@pytest.fixture
def fake_aws(monkeypatch):
    calls: dict[str, list] = {"puts": [], "deletes": [], "ingestion": []}

    def put_object(bucket, key, body, content_type):
        calls["puts"].append(
            {"bucket": bucket, "key": key, "body": body, "content_type": content_type}
        )

    def delete_object(bucket, key):
        calls["deletes"].append((bucket, key))

    def start_ingestion():
        calls["ingestion"].append(True)
        return None

    def get_document_status(s3_uri, ingestion_job_id=None):
        return "pending", None

    monkeypatch.setattr(storage, "put_object", put_object)
    monkeypatch.setattr(storage, "delete_object", delete_object)
    monkeypatch.setattr(kb, "start_ingestion", start_ingestion)
    monkeypatch.setattr(kb, "get_document_status", get_document_status)
    return calls


async def register_and_create_car(client: AsyncClient, email: str) -> tuple[str, str]:
    registered = await client.post(
        "/api/auth/register",
        json={"email": email, "password": "correct-horse"},
    )
    assert registered.status_code == 201
    token = registered.json()["access_token"]
    created = await client.post(
        "/api/cars",
        headers={"Authorization": f"Bearer {token}"},
        json={"make": "Volvo", "model": "V60", "year": date.today().year, "mileage": 1000},
    )
    assert created.status_code == 201
    return token, created.json()["id"]


async def upload_test_document(client: AsyncClient, token: str, car_id: str):
    return await client.post(
        f"/api/cars/{car_id}/documents",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("manual.pdf", b"%PDF-1.7 placeholder", "application/pdf")},
    )


@pytest.mark.asyncio
async def test_non_pdf_bytes_are_rejected_before_storage(client, fake_aws):
    token, car_id = await register_and_create_car(client, "pdf-check@example.com")

    response = await client.post(
        f"/api/cars/{car_id}/documents",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("manual.pdf", b"not a PDF", "application/pdf")},
    )

    assert response.status_code == 422
    assert fake_aws["puts"] == []


@pytest.mark.asyncio
async def test_oversized_pdf_is_rejected(client, fake_aws):
    token, car_id = await register_and_create_car(client, "large-pdf@example.com")

    response = await client.post(
        f"/api/cars/{car_id}/documents",
        headers={"Authorization": f"Bearer {token}"},
        files={
            "file": (
                "manual.pdf",
                b"%PDF-" + b"x" * MAX_PDF_BYTES,
                "application/pdf",
            )
        },
    )

    assert response.status_code == 413
    assert fake_aws["puts"] == []


@pytest.mark.asyncio
async def test_scanned_pdf_is_rejected_with_ocr_message(client, fake_aws):
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    output = BytesIO()
    writer.write(output)
    pdf = output.getvalue()
    token, car_id = await register_and_create_car(client, "scanned-pdf@example.com")

    response = await client.post(
        f"/api/cars/{car_id}/documents",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("scan.pdf", pdf, "application/pdf")},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == SCANNED_PDF_DETAIL
    assert fake_aws["puts"] == []


@pytest.mark.asyncio
async def test_upload_key_and_metadata_are_server_scoped(client, fake_aws, monkeypatch):
    async def accept_test_pdf(file):
        return b"%PDF-1.7 test content"

    monkeypatch.setattr(documents, "validate_pdf_upload", accept_test_pdf)
    token, car_id = await register_and_create_car(client, "metadata@example.com")

    response = await upload_test_document(client, token, car_id)

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "pending"
    assert body["ingestion_job_id"] is None

    user_id = decode_token(token)
    expected_key = f"manuals/{user_id}/{car_id}/{body['id']}.pdf"
    assert [item["key"] for item in fake_aws["puts"]] == [
        expected_key,
        f"{expected_key}.metadata.json",
    ]
    metadata = json.loads(fake_aws["puts"][1]["body"])
    assert metadata == {
        "metadataAttributes": {
            "car_id": car_id,
            "user_id": str(user_id),
            "document_id": body["id"],
        }
    }


@pytest.mark.asyncio
async def test_ingestion_conflict_keeps_document_pending_without_job_id(
    client, fake_aws, monkeypatch
):
    async def accept_test_pdf(file):
        return b"%PDF-1.7 test content"

    monkeypatch.setattr(documents, "validate_pdf_upload", accept_test_pdf)
    token, car_id = await register_and_create_car(client, "conflict@example.com")

    response = await upload_test_document(client, token, car_id)

    assert response.status_code == 201
    assert response.json()["status"] == "pending"
    assert response.json()["ingestion_job_id"] is None
    assert len(fake_aws["ingestion"]) == 1


@pytest.mark.asyncio
async def test_upload_failure_marks_failed_and_hides_aws_error(
    client, fake_aws, monkeypatch
):
    async def accept_test_pdf(file):
        return b"%PDF-1.7 test content"

    def fail_ingestion():
        raise ClientError(
            {"Error": {"Code": "InternalException", "Message": "private AWS detail"}},
            "StartIngestionJob",
        )

    monkeypatch.setattr(documents, "validate_pdf_upload", accept_test_pdf)
    monkeypatch.setattr(kb, "start_ingestion", fail_ingestion)
    token, car_id = await register_and_create_car(client, "failure@example.com")

    response = await upload_test_document(client, token, car_id)
    assert response.status_code == 502
    assert "private AWS detail" not in response.text

    listed = await client.get(
        f"/api/cars/{car_id}/documents",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert listed.status_code == 200
    assert listed.json()[0]["status"] == "failed"
    assert listed.json()[0]["error"]


@pytest.mark.asyncio
async def test_failed_uploads_do_not_block_retry(client, fake_aws, monkeypatch):
    async def accept_test_pdf(file):
        return b"%PDF-1.7 test content"

    def fail_ingestion():
        raise ClientError(
            {"Error": {"Code": "InternalException", "Message": "AWS unavailable"}},
            "StartIngestionJob",
        )

    monkeypatch.setattr(documents, "validate_pdf_upload", accept_test_pdf)
    start_ingestion = kb.start_ingestion
    monkeypatch.setattr(kb, "start_ingestion", fail_ingestion)
    token, car_id = await register_and_create_car(client, "retry-upload@example.com")
    for _ in range(3):
        response = await upload_test_document(client, token, car_id)
        assert response.status_code == 502

    monkeypatch.setattr(kb, "start_ingestion", start_ingestion)
    response = await upload_test_document(client, token, car_id)

    assert response.status_code == 201
    assert response.json()["status"] == "pending"
    listed = await client.get(
        f"/api/cars/{car_id}/documents",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert listed.status_code == 200
    assert sorted(document["status"] for document in listed.json()) == [
        "failed", "failed", "failed", "pending"
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("document_status", ["pending", "ready"])
async def test_fourth_document_for_a_car_returns_409(
    client, fake_aws, monkeypatch, document_status
):
    uploads = iter(range(10))

    async def accept_test_pdf(file):
        # Distinct content per upload: identical bytes would be deduplicated.
        return f"%PDF-1.7 test content {next(uploads)}".encode()

    monkeypatch.setattr(documents, "validate_pdf_upload", accept_test_pdf)
    monkeypatch.setattr(kb, "start_ingestion", lambda: "test-job-id")
    monkeypatch.setattr(
        kb,
        "get_document_status",
        lambda s3_uri, ingestion_job_id=None: (document_status, None),
    )
    token, car_id = await register_and_create_car(client, "document-limit@example.com")
    for _ in range(3):
        response = await upload_test_document(client, token, car_id)
        assert response.status_code == 201
        polled = await client.get(
            f"/api/cars/{car_id}/documents/{response.json()['id']}",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert polled.status_code == 200
        assert polled.json()["status"] == document_status

    response = await upload_test_document(client, token, car_id)
    assert response.status_code == 409
    assert len(fake_aws["puts"]) == 6


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["list", "get", "delete", "upload"])
async def test_other_user_gets_404_for_car_documents(
    client, fake_aws, monkeypatch, operation
):
    async def accept_test_pdf(file):
        return b"%PDF-1.7 test content"

    monkeypatch.setattr(documents, "validate_pdf_upload", accept_test_pdf)
    owner_token, owner_car_id = await register_and_create_car(
        client, f"owner-{operation}@example.com"
    )
    other_token, _ = await register_and_create_car(
        client, f"other-{operation}@example.com"
    )
    uploaded = await upload_test_document(client, owner_token, owner_car_id)
    document_id = uploaded.json()["id"]
    headers = {"Authorization": f"Bearer {other_token}"}
    path = f"/api/cars/{owner_car_id}/documents"

    if operation == "list":
        response = await client.get(path, headers=headers)
    elif operation == "get":
        response = await client.get(f"{path}/{document_id}", headers=headers)
    elif operation == "delete":
        response = await client.delete(f"{path}/{document_id}", headers=headers)
    else:
        response = await client.post(
            path,
            headers=headers,
            files={"file": ("manual.pdf", b"%PDF-1.7", "application/pdf")},
        )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_document_status_poll_retries_ingestion_when_job_id_missing(
    client, fake_aws, monkeypatch
):
    async def accept_test_pdf(file):
        return b"%PDF-1.7 test content"

    monkeypatch.setattr(documents, "validate_pdf_upload", accept_test_pdf)
    token, car_id = await register_and_create_car(client, "poll@example.com")
    uploaded = await upload_test_document(client, token, car_id)
    headers = {"Authorization": f"Bearer {token}"}

    polled = await client.get(
        f"/api/cars/{car_id}/documents/{uploaded.json()['id']}", headers=headers
    )

    assert polled.status_code == 200
    assert polled.json()["status"] == "pending"
    assert len(fake_aws["ingestion"]) == 2


@pytest.mark.asyncio
async def test_delete_removes_objects_reingests_and_deletes_row(
    client, fake_aws, monkeypatch
):
    async def accept_test_pdf(file):
        return b"%PDF-1.7 test content"

    monkeypatch.setattr(documents, "validate_pdf_upload", accept_test_pdf)
    token, car_id = await register_and_create_car(client, "delete-doc@example.com")
    uploaded = await upload_test_document(client, token, car_id)
    document_id = uploaded.json()["id"]

    response = await client.delete(
        f"/api/cars/{car_id}/documents/{document_id}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 204
    assert [key for _, key in fake_aws["deletes"]] == [
        fake_aws["puts"][0]["key"],
        fake_aws["puts"][1]["key"],
    ]
    assert len(fake_aws["ingestion"]) == 2
    remaining = await client.get(
        f"/api/cars/{car_id}/documents",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert remaining.json() == []
