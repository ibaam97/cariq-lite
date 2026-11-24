import asyncio
import logging

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.db import engine

logger = logging.getLogger(__name__)


async def database_is_healthy() -> bool:
    try:
        async with asyncio.timeout(2):
            async with engine.connect() as connection:
                result = await connection.execute(text("SELECT 1"))
                return result.scalar_one() == 1
    except (SQLAlchemyError, OSError, TimeoutError):
        logger.error("Database health check failed.")
        return False
