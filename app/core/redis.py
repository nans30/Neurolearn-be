import asyncio
from time import perf_counter

from redis.asyncio import Redis

from app.core.config import get_settings

_redis_client: Redis | None = None


def get_redis_client() -> Redis:
    global _redis_client
    if _redis_client is None:
        settings = get_settings()
        _redis_client = Redis.from_url(
            settings.REDIS_URL,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=2.0,
            socket_timeout=2.0,
        )
    return _redis_client


async def close_redis() -> None:
    global _redis_client
    if _redis_client is not None:
        await _redis_client.aclose()
        _redis_client = None


async def check_redis_health(timeout_seconds: float = 2.0) -> dict[str, object]:
    """Run a live PING check against Redis."""
    started = perf_counter()
    try:
        client = get_redis_client()
        pong = await asyncio.wait_for(client.ping(), timeout=timeout_seconds)
        latency_ms = round((perf_counter() - started) * 1000, 2)
        return {
            "status": "ok" if pong else "error",
            "latency_ms": latency_ms,
            "details": {"ping": bool(pong)},
        }
    except Exception as exc:
        latency_ms = round((perf_counter() - started) * 1000, 2)
        return {
            "status": "error",
            "latency_ms": latency_ms,
            "error": type(exc).__name__,
            "details": {"message": str(exc)},
        }
