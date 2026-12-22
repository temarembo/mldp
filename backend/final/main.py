import logging

import asyncpg
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError

from lifespan import lifespan
from observability.middleware import MetricsMiddleware
from observability.tracing import TraceMiddleware
from routers.close import router as close_router
from routers.health import router as health_router
from routers.moderation import router as moderation_router
from routers.prediction import router as prediction_router
from routers.simple_prediction import router as simple_prediction_router
from services.errors import (
    ConcurrentUpdateError,
    DatabaseUnavailableError,
    ItemClosedError,
    ItemNotFoundError,
    ModelError,
    ModelRejectedError,
    ModelTimeoutError,
)

logger = logging.getLogger(__name__)
app = FastAPI(title="Модерация объявлений", version="1.0", lifespan=lifespan)
app.add_middleware(MetricsMiddleware)
app.add_middleware(TraceMiddleware)
app.include_router(health_router)
app.include_router(prediction_router)
app.include_router(simple_prediction_router)
app.include_router(moderation_router)
app.include_router(close_router)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=400,
        content={"detail": jsonable_encoder(exc.errors())},
    )


@app.exception_handler(Exception)
async def internal_error_handler(request: Request, exc: Exception):
    logger.error(
        "Request failed",
        exc_info=(type(exc), exc, exc.__traceback__),
        extra={"trace_id": getattr(request.state, "trace_id", "-")},
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
        headers={"X-Request-ID": getattr(request.state, "trace_id", "-")},
    )


@app.get("/")
async def root():
    return {"service": "moderation", "docs": "/docs", "health": "/health/ready"}


@app.exception_handler(ItemClosedError)
async def item_closed_handler(request, exc):
    return JSONResponse(status_code=409, content={"detail": "Item is closed"})


@app.exception_handler(ItemNotFoundError)
async def item_missing_handler(request, exc):
    return JSONResponse(status_code=404, content={"detail": "Item not found"})


@app.exception_handler(RedisError)
async def redis_error_handler(request, exc):
    logger.warning("Redis unavailable: operation was not completed")
    return JSONResponse(status_code=503, content={"detail": "Cache unavailable; retry later"})


@app.exception_handler(ModelTimeoutError)
@app.exception_handler(ModelError)
@app.exception_handler(DatabaseUnavailableError)
@app.exception_handler(ConcurrentUpdateError)
async def unavailable_handler(request, exc):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(asyncpg.PostgresError)
@app.exception_handler(OSError)
@app.exception_handler(TimeoutError)
async def database_error_handler(request, exc):
    return JSONResponse(status_code=503, content={"detail": "Database unavailable; retry later"})


@app.exception_handler(ModelRejectedError)
async def model_rejected_handler(request, exc):
    return JSONResponse(status_code=503, content={"detail": str(exc)}, headers={"Retry-After": "1"})
