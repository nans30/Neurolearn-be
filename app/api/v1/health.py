from datetime import UTC, datetime

from fastapi import APIRouter, Response, status

from app.core.config import get_settings
from app.core.database import check_database_health
from app.core.redis import check_redis_health
from app.shared.schemas import DependencyStatus, HealthResponse, ReadinessResponse

router = APIRouter(prefix="/health", tags=["Health"])


@router.get(
    "",
    response_model=HealthResponse,
    summary="Liveness check",
)
async def liveness_check() -> HealthResponse:
    settings = get_settings()
    return HealthResponse(
        status="ok",
        service=settings.APP_NAME,
        version=settings.APP_VERSION,
        environment=settings.APP_ENV,
        timestamp=datetime.now(UTC),
    )


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    summary="Readiness check for PostgreSQL and Redis",
)
async def readiness_check(response: Response) -> ReadinessResponse:
    settings = get_settings()
    db_result = DependencyStatus(**await check_database_health())
    redis_result = DependencyStatus(**await check_redis_health())

    dependencies = {
        "database": db_result,
        "redis": redis_result,
    }
    all_ok = all(dep.status == "ok" for dep in dependencies.values())

    if not all_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return ReadinessResponse(
        status="ready" if all_ok else "degraded",
        service=settings.APP_NAME,
        version=settings.APP_VERSION,
        timestamp=datetime.now(UTC),
        dependencies=dependencies,
    )
