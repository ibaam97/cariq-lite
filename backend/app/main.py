from fastapi import FastAPI

from app.api.auth import router as auth_router
from app.api.cars import router as cars_router
from app.api.conversations import router as conversations_router
from app.api.documents import router as documents_router

app = FastAPI(title="CarIQ Lite API")
app.include_router(auth_router)
app.include_router(cars_router)
app.include_router(documents_router)
app.include_router(conversations_router)


@app.get("/health", tags=["health"])
async def health() -> dict[str, str]:
    return {"status": "ok"}
