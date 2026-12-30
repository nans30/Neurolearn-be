from collections.abc import AsyncGenerator

import httpx
import pytest
from app.main import create_app


@pytest.fixture
async def client() -> AsyncGenerator[httpx.AsyncClient, None]:
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
        yield async_client
