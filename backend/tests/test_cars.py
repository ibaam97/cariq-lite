from datetime import date

import pytest


async def register(client, email: str) -> str:
    response = await client.post(
        "/api/auth/register",
        json={"email": email, "password": "correct-horse"},
    )
    assert response.status_code == 201
    return response.json()["access_token"]


async def create_car(client, token: str) -> str:
    response = await client.post(
        "/api/cars",
        headers={"Authorization": f"Bearer {token}"},
        json={"make": "Volvo", "model": "V60", "year": 2022, "mileage": 25000},
    )
    assert response.status_code == 201
    return response.json()["id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["get", "patch", "delete"])
async def test_other_user_gets_404_for_car_operations(client, method):
    owner_token = await register(client, "owner@example.com")
    other_token = await register(client, "other@example.com")
    car_id = await create_car(client, owner_token)

    response = await client.request(
        method.upper(),
        f"/api/cars/{car_id}",
        headers={"Authorization": f"Bearer {other_token}"},
        json={"mileage": 30000} if method == "patch" else None,
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_car_crud_and_list_are_scoped_to_user(client):
    token = await register(client, "driver@example.com")
    car_id = await create_car(client, token)
    headers = {"Authorization": f"Bearer {token}"}

    fetched = await client.get(f"/api/cars/{car_id}", headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["make"] == "Volvo"

    updated = await client.patch(
        f"/api/cars/{car_id}", headers=headers, json={"mileage": 26000}
    )
    assert updated.status_code == 200
    assert updated.json()["mileage"] == 26000

    listed = await client.get("/api/cars", headers=headers)
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    deleted = await client.delete(f"/api/cars/{car_id}", headers=headers)
    assert deleted.status_code == 204
    assert (await client.get(f"/api/cars/{car_id}", headers=headers)).status_code == 404


@pytest.mark.asyncio
async def test_health_is_available_without_auth(client, monkeypatch):
    async def database_available():
        return True

    monkeypatch.setattr(
        "app.services.health.database_is_healthy", database_available
    )
    response = await client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}

    openapi = await client.get("/api/openapi.json")
    assert openapi.status_code == 200
    assert "/api/health" in openapi.json()["paths"]
    assert "/api/cars" in openapi.json()["paths"]
    assert (await client.get("/api/docs")).status_code == 200
    assert (await client.get("/health")).status_code == 404


@pytest.mark.asyncio
async def test_car_rejects_null_patch_and_year_above_next_year(client):
    token = await register(client, "driver@example.com")
    car_id = await create_car(client, token)
    headers = {"Authorization": f"Bearer {token}"}

    null_patch = await client.patch(
        f"/api/cars/{car_id}", headers=headers, json={"mileage": None}
    )
    assert null_patch.status_code == 422

    too_new = await client.post(
        "/api/cars",
        headers=headers,
        json={
            "make": "Volvo",
            "model": "V60",
            "year": date.today().year + 2,
            "mileage": 0,
        },
    )
    assert too_new.status_code == 422
