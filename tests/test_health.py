import httpx
import pytest
from app.api.v1 import health as health_module


@pytest.mark.asyncio
async def test_liveness_returns_ok_and_request_id(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.headers.get("X-Request-ID")
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "Neuro Learn AI API"
    assert body["version"] == "0.1.0"
    assert "timestamp" in body


@pytest.mark.asyncio
async def test_readiness_ready_when_dependencies_ok(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def ok_db() -> dict[str, object]:
        return {"status": "ok", "latency_ms": 1.2, "details": {"pgvector_enabled": True}}

    async def ok_redis() -> dict[str, object]:
        return {"status": "ok", "latency_ms": 0.8, "details": {"ping": True}}

    monkeypatch.setattr(health_module, "check_database_health", ok_db)
    monkeypatch.setattr(health_module, "check_redis_health", ok_redis)

    response = await client.get("/api/v1/health/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["dependencies"]["database"]["status"] == "ok"
    assert body["dependencies"]["redis"]["status"] == "ok"


@pytest.mark.asyncio
async def test_readiness_degraded_returns_503(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def failing_db() -> dict[str, object]:
        return {
            "status": "error",
            "latency_ms": 5.0,
            "error": "ConnectionRefusedError",
            "details": {"message": "Connection refused"},
        }

    async def ok_redis() -> dict[str, object]:
        return {"status": "ok", "latency_ms": 1.0, "details": {"ping": True}}

    monkeypatch.setattr(health_module, "check_database_health", failing_db)
    monkeypatch.setattr(health_module, "check_redis_health", ok_redis)

    response = await client.get("/api/v1/health/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["dependencies"]["database"]["status"] == "error"


@pytest.mark.asyncio
async def test_unknown_route_returns_standard_error_envelope(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "HTTP_404"
    assert "message" in body["error"]
    assert body["request_id"]


def test_settings_parses_comma_separated_cors_origins(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import Settings

    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000, https://neurolearn.example.com")
    parsed = Settings(_env_file=None)
    assert parsed.CORS_ORIGINS == ["http://localhost:3000", "https://neurolearn.example.com"]
