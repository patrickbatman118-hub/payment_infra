import pytest


@pytest.mark.asyncio
async def test_health_ok(api_client):
    resp = await api_client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_health_ready_ok(api_client):
    resp = await api_client.get("/health/ready")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
