from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
import pytest

from app.core.config import get_settings


@pytest.mark.asyncio
async def test_register_and_login(client):
    registered = await client.post(
        "/api/auth/register",
        json={"email": "driver@example.com", "password": "correct-horse"},
    )
    assert registered.status_code == 201
    assert registered.json()["token_type"] == "bearer"
    assert registered.json()["access_token"]

    logged_in = await client.post(
        "/api/auth/login",
        json={"email": "driver@example.com", "password": "correct-horse"},
    )
    assert logged_in.status_code == 200
    assert logged_in.json()["access_token"]


@pytest.mark.asyncio
async def test_bad_password_returns_401(client):
    await client.post(
        "/api/auth/register",
        json={"email": "driver@example.com", "password": "correct-horse"},
    )

    response = await client.post(
        "/api/auth/login",
        json={"email": "driver@example.com", "password": "wrong-password"},
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_expired_token_returns_401(client):
    expired_token = jwt.encode(
        {
            "sub": str(uuid4()),
            "exp": datetime.now(timezone.utc) - timedelta(minutes=1),
        },
        get_settings().jwt_secret.get_secret_value(),
        algorithm="HS256",
    )

    response = await client.get(
        "/api/cars", headers={"Authorization": f"Bearer {expired_token}"}
    )
    assert response.status_code == 401
