import os
from collections.abc import AsyncGenerator

import httpx
import pytest
from app.core.config import get_settings
from app.core.database import close_database
from app.core.rate_limit import reset_memory_rate_limiter
from app.core.redis import close_redis
from app.main import create_app


@pytest.fixture
async def client() -> AsyncGenerator[httpx.AsyncClient, None]:
    prev_env = os.environ.get("APP_ENV")
    os.environ["APP_ENV"] = "test"
    get_settings.cache_clear()
    reset_memory_rate_limiter()

    app = create_app()
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as async_client:
            yield async_client
    finally:
        await close_redis()
        await close_database()
        if prev_env is None:
            os.environ.pop("APP_ENV", None)
        else:
            os.environ["APP_ENV"] = prev_env
        get_settings.cache_clear()
