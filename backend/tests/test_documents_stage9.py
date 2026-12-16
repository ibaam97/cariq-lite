"""Stage 9: content-hash dedupe, manual replacement (supersede) and reconciliation."""

import json

import pytest
from botocore.exceptions import ClientError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models import Base
from app.models.document import Document
from app.services import documents, kb, reconcile, storage
from tests.test_documents import fake_aws, register_and_create_car  # noqa: F401


@pytest.fixture
def pdf_bytes(monkeypatch):
    """Let each test choose the uploaded bytes without building real PDFs."""
    queue: list[bytes] = []

    async def accept(file):
        return queue.pop(0)

    monkeypatch.setattr(documents, "validate_pdf_upload", accept)
    return queue


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


async def _upload(client, token, car_id):
    return await client.post(
        f"/api/cars/{car_id}/documents",
        headers=_auth(token),
        files={"file": ("manual.pdf", b"ignored", "application/pdf")},
    )


async def _replace(client, token, car_id, document_id):
    return await client.put(
        f"/api/cars/{car_id}/documents/{document_id}",
        headers=_auth(token),
        files={"file": ("manual-v2.pdf", b"ignored", "application/pdf")},
    )


async def _make_ready(client, token, car_id, document_id, monkeypatch):
    monkeypatch.setattr(kb, "start_ingestion", lambda: "job-ready")
    monkeypatch.setattr(kb, "get_document_status", lambda *_a, **_k: ("ready", None))
    polled = await client.get(
        f"/api/cars/{car_id}/documents/{document_id}", headers=_auth(token)
    )
    assert polled.json()["status"] == "ready"


@pytest.mark.asyncio
async def test_same_content_is_not_reingested(client, fake_aws, pdf_bytes):  # noqa: F811
    token, car_id = await register_and_create_car(client, "dedupe@example.com")
    pdf_bytes.extend([b"%PDF same", b"%PDF same"])

    first = await _upload(client, token, car_id)
    second = await _upload(client, token, car_id)

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert len(fake_aws["puts"]) == 2  # PDF + metadata once
    assert len(fake_aws["ingestion"]) == 1


@pytest.mark.asyncio
async def test_failed_upload_does_not_block_same_content_retry(
    client, fake_aws, pdf_bytes, monkeypatch  # noqa: F811
):
    token, car_id = await register_and_create_car(client, "dedupe-failed@example.com")
    pdf_bytes.extend([b"%PDF retry", b"%PDF retry"])

    def broken_put(*_args):
        raise ClientError({"Error": {"Code": "InternalError", "Message": "x"}}, "PutObject")

    monkeypatch.setattr(storage, "put_object", broken_put)
    failed = await _upload(client, token, car_id)
    assert failed.status_code == 502

    monkeypatch.setattr(storage, "put_object", lambda *args: fake_aws["puts"].append(args))
    retried = await _upload(client, token, car_id)
    assert retried.status_code == 201
    assert retried.json()["id"] != failed.json().get("id")


@pytest.mark.asyncio
async def test_replace_supersedes_old_manual_with_one_sync(
    client, fake_aws, pdf_bytes, monkeypatch  # noqa: F811
):
    token, car_id = await register_and_create_car(client, "replace@example.com")
    pdf_bytes.extend([b"%PDF v1", b"%PDF v2"])
    old = (await _upload(client, token, car_id)).json()
    await _make_ready(client, token, car_id, old["id"], monkeypatch)
    ingestions_before = len(fake_aws["ingestion"])
    started: list[bool] = []
    monkeypatch.setattr(kb, "start_ingestion", lambda: started.append(True) or "job-ready")

    replaced = await _replace(client, token, car_id, old["id"])

    assert replaced.status_code == 201
    new = replaced.json()
    assert new["id"] != old["id"]
    assert new["status"] == "pending"
    listed = {
        doc["id"]: doc
        for doc in (
            await client.get(f"/api/cars/{car_id}/documents", headers=_auth(token))
        ).json()
    }
    assert listed[old["id"]]["status"] == "superseded"
    assert listed[old["id"]]["superseded_at"] is not None
    deleted_keys = [key for _bucket, key in fake_aws["deletes"]]
    assert any(key.endswith(f"{old['id']}.pdf") for key in deleted_keys)
    assert any(key.endswith(f"{old['id']}.pdf.metadata.json") for key in deleted_keys)
    assert len(fake_aws["ingestion"]) == ingestions_before  # fake replaced above
    assert new["ingestion_job_id"] == "job-ready"
    assert started == [True]  # one sync covers both the add and the removal
    metadata = json.loads(fake_aws["puts"][-1]["body"])
    assert metadata["metadataAttributes"]["document_id"] == new["id"]


@pytest.mark.asyncio
async def test_replace_with_identical_file_is_a_no_op(
    client, fake_aws, pdf_bytes, monkeypatch  # noqa: F811
):
    token, car_id = await register_and_create_car(client, "replace-same@example.com")
    pdf_bytes.extend([b"%PDF same", b"%PDF same"])
    old = (await _upload(client, token, car_id)).json()
    await _make_ready(client, token, car_id, old["id"], monkeypatch)

    replaced = await _replace(client, token, car_id, old["id"])

    assert replaced.status_code == 200
    assert replaced.json()["id"] == old["id"]
    assert replaced.json()["status"] == "ready"
    assert fake_aws["deletes"] == []


@pytest.mark.asyncio
async def test_replacing_a_pending_manual_returns_409(client, fake_aws, pdf_bytes):  # noqa: F811
    token, car_id = await register_and_create_car(client, "replace-pending@example.com")
    pdf_bytes.extend([b"%PDF v1", b"%PDF v2"])
    old = (await _upload(client, token, car_id)).json()

    replaced = await _replace(client, token, car_id, old["id"])

    assert replaced.status_code == 409
    assert fake_aws["deletes"] == []


@pytest.mark.asyncio
async def test_s3_delete_failure_during_replace_still_succeeds(
    client, fake_aws, pdf_bytes, monkeypatch  # noqa: F811
):
    token, car_id = await register_and_create_car(client, "replace-delete@example.com")
    pdf_bytes.extend([b"%PDF v1", b"%PDF v2"])
    old = (await _upload(client, token, car_id)).json()
    await _make_ready(client, token, car_id, old["id"], monkeypatch)

    def broken_delete(*_args):
        raise ClientError({"Error": {"Code": "AccessDenied", "Message": "x"}}, "DeleteObject")

    monkeypatch.setattr(storage, "delete_object", broken_delete)
    replaced = await _replace(client, token, car_id, old["id"])

    assert replaced.status_code == 201


@pytest.mark.asyncio
async def test_other_user_cannot_replace(client, fake_aws, pdf_bytes):  # noqa: F811
    token, car_id = await register_and_create_car(client, "replace-owner@example.com")
    other_token, _ = await register_and_create_car(client, "replace-other@example.com")
    pdf_bytes.extend([b"%PDF v1", b"%PDF v2"])
    old = (await _upload(client, token, car_id)).json()

    replaced = await _replace(client, other_token, car_id, old["id"])

    assert replaced.status_code == 404


# --- reconciliation -----------------------------------------------------------


@pytest.fixture
async def session_factory():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    yield factory
    await engine.dispose()


async def _seed_pending(factory, **values) -> Document:
    from datetime import date

    from app.models.car import Car
    from app.models.user import User

    async with factory() as db:
        user = User(email=f"r{id(values)}@example.com", password_hash="x")
        db.add(user)
        await db.flush()
        car = Car(user_id=user.id, make="Volvo", model="V60", year=date.today().year, mileage=1)
        db.add(car)
        await db.flush()
        document = Document(
            user_id=user.id,
            car_id=car.id,
            s3_key=f"manuals/{user.id}/{car.id}/doc.pdf",
            filename="doc.pdf",
            status="pending",
            **values,
        )
        db.add(document)
        await db.commit()
        return document


async def _reload(factory, document_id) -> Document:
    async with factory() as db:
        return (
            await db.execute(select(Document).where(Document.id == document_id))
        ).scalar_one()


@pytest.mark.asyncio
async def test_reconcile_marks_ready(session_factory, monkeypatch):
    document = await _seed_pending(session_factory, ingestion_job_id="job-1")
    monkeypatch.setattr(kb, "get_document_status", lambda *_a: ("ready", None))

    counts = await reconcile.reconcile_pending_documents(session_factory)

    assert counts["checked"] == 1 and counts["ready"] == 1
    assert (await _reload(session_factory, document.id)).status == "ready"


@pytest.mark.asyncio
async def test_reconcile_retries_failed_ingestion_exactly_once(session_factory, monkeypatch):
    document = await _seed_pending(session_factory, ingestion_job_id="job-1")
    started: list[str] = []
    monkeypatch.setattr(kb, "get_document_status", lambda *_a: ("failed", "parse error"))
    monkeypatch.setattr(kb, "start_ingestion", lambda: started.append("x") or "job-2")

    first = await reconcile.reconcile_pending_documents(session_factory)
    after_first = await _reload(session_factory, document.id)
    second = await reconcile.reconcile_pending_documents(session_factory)
    after_second = await _reload(session_factory, document.id)

    assert first["retried"] == 1
    assert after_first.status == "pending"
    assert after_first.ingestion_retries == 1
    assert after_first.ingestion_job_id == "job-2"
    assert second["failed"] == 1
    assert after_second.status == "failed"
    assert after_second.error == "parse error"
    assert started == ["x"]  # bounded: no second retry


@pytest.mark.asyncio
async def test_reconcile_starts_missing_ingestion(session_factory, monkeypatch):
    document = await _seed_pending(session_factory, ingestion_job_id=None)
    monkeypatch.setattr(kb, "start_ingestion", lambda: "job-new")
    monkeypatch.setattr(kb, "get_document_status", lambda *_a: ("pending", None))

    await reconcile.reconcile_pending_documents(session_factory)

    reloaded = await _reload(session_factory, document.id)
    assert reloaded.ingestion_job_id == "job-new"
    assert reloaded.status == "pending"


@pytest.mark.asyncio
async def test_reconcile_survives_aws_errors(session_factory, monkeypatch):
    document = await _seed_pending(session_factory, ingestion_job_id="job-1")

    def broken(*_a):
        raise ClientError({"Error": {"Code": "Throttling", "Message": "x"}}, "GetDocs")

    monkeypatch.setattr(kb, "get_document_status", broken)

    counts = await reconcile.reconcile_pending_documents(session_factory)

    assert counts["checked"] == 1
    assert (await _reload(session_factory, document.id)).status == "pending"


@pytest.mark.asyncio
async def test_reconcile_skips_when_another_runner_holds_the_lock(
    session_factory, monkeypatch
):
    await _seed_pending(session_factory, ingestion_job_id="job-1")

    async def locked(_db):
        return False

    monkeypatch.setattr(reconcile, "_try_lock", locked)

    counts = await reconcile.reconcile_pending_documents(session_factory)

    assert counts == {
        "checked": 0, "ready": 0, "failed": 0, "retried": 0, "skipped_locked": 1
    }
