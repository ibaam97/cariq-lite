import os
from collections.abc import AsyncIterator

os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://cariq:cariq-local@localhost:5432/cariq"
)
os.environ.setdefault("JWT_SECRET", "test-secret-that-is-long-enough-for-tests")
os.environ.setdefault("AWS_REGION", "eu-west-1")
os.environ.setdefault("S3_UPLOADS_BUCKET", "test-cariq-uploads")
os.environ.setdefault("KB_ID", "test-kb-id")
os.environ.setdefault("KB_DATA_SOURCE_ID", "test-data-source")
# Tests must never send traces to LangSmith, even if the developer's shell enables it.
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.db import get_db
from app.main import app
from app.models import Base


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    session_factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()
