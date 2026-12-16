from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_car_or_404
from app.core.db import get_db
from app.core.security import get_current_user
from app.models.car import Car
from app.models.document import Document
from app.models.user import User
from app.schemas.documents import DocumentResponse
from app.services import documents

router = APIRouter(prefix="/cars/{car_id}/documents", tags=["documents"])


@router.post("", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    car_id: UUID,
    response: Response,
    file: Annotated[UploadFile, File()],
    _: Annotated[Car, Depends(get_car_or_404)],
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Document:
    content = await documents.validate_pdf_upload(file)
    document, created = await documents.upload_document(
        db,
        user.id,
        car_id,
        file.filename or "manual.pdf",
        content,
    )
    if not created:
        # Same file already uploaded for this car: nothing new was ingested.
        response.status_code = status.HTTP_200_OK
    return document


@router.get("", response_model=list[DocumentResponse])
async def get_documents(
    car_id: UUID,
    _: Annotated[Car, Depends(get_car_or_404)],
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[Document]:
    return await documents.list_documents(db, user.id, car_id)


@router.get("/{document_id}", response_model=DocumentResponse)
async def get_document(
    car_id: UUID,
    document_id: UUID,
    _: Annotated[Car, Depends(get_car_or_404)],
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Document:
    return await documents.refresh_document_status(
        db, user.id, car_id, document_id
    )


@router.put("/{document_id}", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED)
async def replace_document(
    car_id: UUID,
    document_id: UUID,
    response: Response,
    file: Annotated[UploadFile, File()],
    _: Annotated[Car, Depends(get_car_or_404)],
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Document:
    """Replace a manual with a new version; the old one is superseded."""
    content = await documents.validate_pdf_upload(file)
    document, created = await documents.replace_document(
        db,
        user.id,
        car_id,
        document_id,
        file.filename or "manual.pdf",
        content,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return document


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_document(
    car_id: UUID,
    document_id: UUID,
    _: Annotated[Car, Depends(get_car_or_404)],
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    await documents.delete_document(db, user.id, car_id, document_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
