import asyncio

import asyncpg
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from redis.exceptions import RedisError

from repositories.common import connection
from services.errors import DatabaseUnavailableError

router = APIRouter()


@router.get("/metrics", include_in_schema=False)
async def metrics():
    return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})


@router.get("/health/live")
async def live():
    return {"status": "ok"}


@router.get("/health/ready")
async def ready(request: Request):
    states = {}
    try:
        async with asyncio.timeout(0.5):
            async with connection(request.app.state.db_pool) as conn:
                await conn.fetchval("SELECT 1")
        states["postgres"] = "ok"
    except (OSError, asyncpg.PostgresError, DatabaseUnavailableError):
        states["postgres"] = "unavailable"
    try:
        async with asyncio.timeout(0.2):
            await request.app.state.cache.client.ping()
        states["redis"] = "ok"
    except (OSError, RedisError):
        states["redis"] = "unavailable"
    status = (
        "unavailable"
        if states["postgres"] != "ok"
        else ("ok" if states["redis"] == "ok" else "degraded")
    )
    return JSONResponse(
        status_code=503 if status == "unavailable" else 200,
        content={"status": status, "dependencies": states},
    )
