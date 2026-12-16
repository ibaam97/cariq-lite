"""Create or reuse development-only evaluation users, cars and a manual."""

import argparse
import asyncio
import json
import secrets
import sys
import time
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException, UploadFile
from starlette.datastructures import Headers

EVALS_DIR = Path(__file__).resolve().parent
DEFAULT_FIXTURES = EVALS_DIR / "fixtures.json"
DEFAULT_EMAIL = "cariq-lite-eval@example.invalid"


def _read_fixtures(path: Path) -> dict:
    if not path.exists():
        return {"version": 1, "cars": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("version") != 1 or not isinstance(data.get("cars"), dict):
        raise ValueError(f"Invalid evaluation fixtures file: {path}")
    return data


def _write_fixtures(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manual", type=Path, help="Local, text-based owner manual PDF")
    parser.add_argument("--make")
    parser.add_argument("--model")
    parser.add_argument("--year", type=int)
    parser.add_argument("--mileage", type=int, default=0)
    parser.add_argument("--email", default=DEFAULT_EMAIL, help="Dedicated eval account")
    parser.add_argument("--reuse-user-id", type=UUID, help="Owner of an existing manual car")
    parser.add_argument("--manual-car-id", type=UUID, help="Existing car with an ingested manual")
    parser.add_argument("--document-id", type=UUID, help="Select a document when a car has several")
    parser.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    parser.add_argument("--wait-seconds", type=int, default=600)
    parser.add_argument("--poll-seconds", type=int, default=10)
    return parser


async def setup(args: argparse.Namespace) -> dict:
    from app.core.db import SessionLocal
    from app.schemas.cars import CarCreate
    from app.services.auth import get_user_by_email, get_user_by_id, register_user
    from app.services.cars import create_car, get_car_or_404
    from app.services.documents import (
        get_document_or_404,
        list_documents,
        refresh_document_status,
        upload_document,
        validate_pdf_upload,
    )

    if args.wait_seconds < 0 or args.poll_seconds <= 0:
        raise ValueError("Use a nonnegative --wait-seconds and a positive --poll-seconds.")
    if (args.reuse_user_id is None) != (args.manual_car_id is None):
        raise ValueError("--reuse-user-id and --manual-car-id must be supplied together.")
    if args.reuse_user_id and args.manual:
        raise ValueError("Choose either an existing manual car or --manual, not both.")

    data = _read_fixtures(args.fixtures)
    cars = data["cars"]
    if args.reuse_user_id and data.get("user_id") not in {None, str(args.reuse_user_id)}:
        raise ValueError("The fixture file already refers to a different user.")
    if args.manual_car_id and cars.get("manual") not in {None, str(args.manual_car_id)}:
        raise ValueError("The fixture file already refers to a different manual car.")
    if not data.get("user_id") and not args.reuse_user_id:
        if not (args.manual and args.make and args.model and args.year):
            raise ValueError(
                "For new fixtures provide --manual, --make, --model and --year; "
                "alternatively provide --reuse-user-id and --manual-car-id."
            )

    manual_content = None
    if args.manual:
        with args.manual.open("rb") as file:
            upload = UploadFile(
                file=file,
                filename=args.manual.name,
                headers=Headers({"content-type": "application/pdf"}),
            )
            manual_content = await validate_pdf_upload(upload)

    async with SessionLocal() as db:
        if data.get("user_id") or args.reuse_user_id:
            user_id = UUID(data.get("user_id") or str(args.reuse_user_id))
            user = await get_user_by_id(db, user_id)
            if user is None:
                raise ValueError("The evaluation user in the fixture file does not exist.")
        else:
            user = await get_user_by_email(db, args.email)
            if user is None:
                user = await register_user(db, args.email, secrets.token_urlsafe(32))
            user_id = user.id
        if not data.get("user_id"):
            data["user_id"] = str(user_id)
            _write_fixtures(args.fixtures, data)

        if args.manual_car_id and not cars.get("manual"):
            manual_car = await get_car_or_404(db, user_id, args.manual_car_id)
            cars["manual"] = str(args.manual_car_id)
            _write_fixtures(args.fixtures, data)
        elif cars.get("manual"):
            manual_car = await get_car_or_404(db, user_id, UUID(cars["manual"]))
        else:
            car_data = CarCreate(
                make=args.make,
                model=args.model,
                year=args.year,
                mileage=args.mileage,
            )
            manual_car = await create_car(db, user_id, car_data)
            cars["manual"] = str(manual_car.id)
            _write_fixtures(args.fixtures, data)

        if cars.get("no_manual"):
            no_manual_car = await get_car_or_404(db, user_id, UUID(cars["no_manual"]))
        else:
            no_manual_car = await create_car(
                db,
                user_id,
                CarCreate(
                    make=manual_car.make,
                    model=manual_car.model,
                    year=manual_car.year,
                    mileage=manual_car.mileage,
                ),
            )
            cars["no_manual"] = str(no_manual_car.id)
            _write_fixtures(args.fixtures, data)

        if manual_car.id == no_manual_car.id:
            raise ValueError("The manual and no-manual fixtures must be different cars.")
        if (manual_car.make, manual_car.model) != (no_manual_car.make, no_manual_car.model):
            raise ValueError("The evaluation cars must have the same make and model.")
        if await list_documents(db, user_id, no_manual_car.id):
            raise ValueError("The no-manual evaluation car has documents; use an empty car.")

        documents = await list_documents(db, user_id, manual_car.id)
        selected_id = args.document_id or (
            UUID(data["manual_document_id"]) if data.get("manual_document_id") else None
        )
        if selected_id is not None:
            document = await get_document_or_404(db, user_id, manual_car.id, selected_id)
        elif len(documents) == 1:
            document = documents[0]
        elif len(documents) > 1:
            raise ValueError("The manual car has multiple documents; supply --document-id.")
        elif manual_content is not None and args.manual is not None:
            document, _created = await upload_document(
                db, user_id, manual_car.id, args.manual.name, manual_content
            )
        else:
            raise ValueError("The manual car has no document; supply --manual.")

        data["manual_document_id"] = str(document.id)
        _write_fixtures(args.fixtures, data)
        deadline = time.monotonic() + args.wait_seconds
        while document.status == "pending":
            document = await refresh_document_status(
                db, user_id, manual_car.id, document.id
            )
            if document.status != "pending":
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(
                    "Manual ingestion is still pending. Re-run fixture setup to poll again."
                )
            await asyncio.sleep(min(args.poll_seconds, remaining))
        if document.status != "ready":
            raise RuntimeError(
                f"Manual ingestion is {document.status}; inspect the document before retrying."
            )

    return data


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        data = asyncio.run(setup(args))
    except (ValueError, RuntimeError, FileNotFoundError, HTTPException) as error:
        message = error.detail if isinstance(error, HTTPException) else str(error)
        print(f"Fixture setup failed: {message}", file=sys.stderr)
        return 1
    print(f"Evaluation fixtures are ready: {args.fixtures}")
    print(f"Manual car: {data['cars']['manual']}; no-manual car: {data['cars']['no_manual']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
