import pytest


async def register(client, email: str) -> str:
    response = await client.post(
        "/api/auth/register",
        json={"email": email, "password": "correct-horse"},
    )
    assert response.status_code == 201
    return response.json()["access_token"]


@pytest.mark.asyncio
async def test_preferences_default_update_and_forget_are_user_scoped(client):
    owner_token = await register(client, "preferences-owner@example.com")
    other_token = await register(client, "preferences-other@example.com")
    owner_headers = {"Authorization": f"Bearer {owner_token}"}
    other_headers = {"Authorization": f"Bearer {other_token}"}

    initial = await client.get("/api/me/preferences", headers=owner_headers)
    assert initial.status_code == 200
    assert initial.json() == {
        "experience_level": "intermediate",
        "units": "metric",
        "detail_level": "detailed",
        "updated_at": None,
    }

    updated = await client.put(
        "/api/me/preferences",
        headers=owner_headers,
        json={
            "experience_level": "expert",
            "units": "imperial",
            "detail_level": "brief",
        },
    )
    assert updated.status_code == 200
    assert updated.json()["experience_level"] == "expert"
    assert updated.json()["units"] == "imperial"
    assert updated.json()["detail_level"] == "brief"
    assert updated.json()["updated_at"] is not None

    other = await client.get("/api/me/preferences", headers=other_headers)
    assert other.json()["experience_level"] == "intermediate"
    assert other.json()["units"] == "metric"

    forgotten = await client.post(
        "/api/me/preferences/forget", headers=owner_headers
    )
    assert forgotten.status_code == 200
    assert {
        key: forgotten.json()[key]
        for key in ("experience_level", "units", "detail_level")
    } == {
        "experience_level": "intermediate",
        "units": "metric",
        "detail_level": "detailed",
    }
    fetched = await client.get("/api/me/preferences", headers=owner_headers)
    assert fetched.json() == forgotten.json()


@pytest.mark.asyncio
async def test_preferences_reject_invalid_values_and_require_authentication(client):
    token = await register(client, "preferences-validation@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    invalid = await client.put(
        "/api/me/preferences",
        headers=headers,
        json={
            "experience_level": "novice",
            "units": "metric",
            "detail_level": "brief",
        },
    )
    unauthenticated = await client.get("/api/me/preferences")

    assert invalid.status_code == 422
    assert unauthenticated.status_code == 401
