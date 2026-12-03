import os
from urllib.parse import urlparse

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from fastapi_sqlalchemy_lab import AlertEvent, Base, DeviceNode, app, get_db


TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")

if TEST_DATABASE_URL:
    parsed = urlparse(TEST_DATABASE_URL)
    if parsed.path.rstrip("/").rsplit("/", 1)[-1] != "netpulse_test_db":
        raise RuntimeError(
            "TEST_DATABASE_URL must target only the dedicated netpulse_test_db schema"
        )


@pytest_asyncio.fixture
async def test_db(tmp_path):
    if TEST_DATABASE_URL:
        test_url = TEST_DATABASE_URL
    else:
        test_url = f"sqlite+aiosqlite:///{tmp_path / 'netpulse_test.db'}"

    engine = create_async_engine(test_url, future=True)
    session_factory = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False
    )

    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)

        yield engine, session_factory
    finally:
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.drop_all)
        finally:
            app.dependency_overrides.pop(get_db, None)
            await engine.dispose()


@pytest_asyncio.fixture
async def client(test_db):
    engine, session_factory = test_db

    async def override_get_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_onboard_device_creates_node_and_initial_alert(client):
    resp = await client.post(
        "/devices",
        json={"hostname": "cisco-core-01", "ip_address": "10.20.1.10"},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["hostname"] == "cisco-core-01"
    assert data["status"] == "ACTIVE"
    assert len(data["alerts"]) == 1
    assert data["alerts"][0]["severity"] == "INFO"


@pytest.mark.asyncio
async def test_duplicate_hostname_returns_409_and_rolls_back_atomically(
    client, test_db
):
    payload = {"hostname": "dist-sw-02", "ip_address": "10.20.2.20"}
    first = await client.post("/devices", json=payload)
    assert first.status_code == 201

    duplicate = await client.post("/devices", json=payload)
    assert duplicate.status_code == 409

    _, session_factory = test_db
    async with session_factory() as assertion_session:
        device_count = (
            await assertion_session.execute(select(func.count(DeviceNode.id)))
        ).scalar_one()
        alert_count = (
            await assertion_session.execute(select(func.count(AlertEvent.id)))
        ).scalar_one()

    assert device_count == 1
    assert alert_count == 1


@pytest.mark.asyncio
async def test_update_status_appends_warning_alert_and_lists_devices(client):
    created = (
        await client.post(
            "/devices",
            json={"hostname": "wan-gw-01", "ip_address": "172.16.0.1"},
        )
    ).json()
    device_id = created["id"]

    patch_resp = await client.patch(
        f"/devices/{device_id}/status?new_status=MAINTENANCE"
    )
    assert patch_resp.status_code == 200
    updated = patch_resp.json()
    assert updated["status"] == "MAINTENANCE"
    assert len(updated["alerts"]) == 2
    assert updated["alerts"][0]["severity"] == "INFO"
    assert updated["alerts"][-1]["severity"] == "WARNING"

    list_resp = await client.get("/devices")
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 1


@pytest.mark.asyncio
async def test_update_nonexistent_device_returns_404(client):
    resp = await client.patch("/devices/9999/status?new_status=OFFLINE")
    assert resp.status_code == 404
