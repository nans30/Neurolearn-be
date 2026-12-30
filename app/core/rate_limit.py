from collections import defaultdict
from collections.abc import Callable
from time import monotonic

from fastapi import Request, status

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.core.redis import get_redis_client

_memory_buckets: dict[str, list[float]] = defaultdict(list)


def reset_memory_rate_limiter() -> None:
    """Clear in-memory fallback buckets (used in automated tests)."""
    _memory_buckets.clear()


def rate_limit(
    *,
    scope: str,
    max_requests: int | None = None,
    window_seconds: int | None = None,
) -> Callable[[Request], object]:
    """Dependency enforcing a fixed-window rate limit backed by Redis with local fallback."""

    async def _enforce(request: Request) -> None:
        settings = get_settings()
        if settings.APP_ENV == "test":
            return

        limit = max_requests or settings.AUTH_RATE_LIMIT_REQUESTS
        window = window_seconds or settings.AUTH_RATE_LIMIT_WINDOW_SECONDS
        client_ip = request.client.host if request.client else "unknown"
        bucket_key = f"rl:{scope}:{client_ip}"

        try:
            redis_client = get_redis_client()
            current = await redis_client.incr(bucket_key)
            if current == 1:
                await redis_client.expire(bucket_key, window)
            if current > limit:
                raise AppError(
                    code="RATE_LIMIT_EXCEEDED",
                    message="Too many requests. Please try again shortly.",
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                )
            return
        except AppError:
            raise
        except Exception:
            # Fallback to per-process sliding window if Redis is temporarily unavailable
            now = monotonic()
            cutoff = now - window
            entries = [ts for ts in _memory_buckets[bucket_key] if ts > cutoff]
            entries.append(now)
            _memory_buckets[bucket_key] = entries
            if len(entries) > limit:
                raise AppError(
                    code="RATE_LIMIT_EXCEEDED",
                    message="Too many requests. Please try again shortly.",
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                ) from None

    return _enforce
