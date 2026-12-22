import asyncio
from contextlib import asynccontextmanager
from time import perf_counter

from fastapi import FastAPI

from clients.postgres import open_pool
from clients.redis import cache_context
from observability.metrics import event_loop_lag
from settings import model_settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    model_settings()
    pool = await open_pool()
    app.state.db_pool = pool

    async def observe_loop():
        while True:
            started = perf_counter()
            await asyncio.sleep(0.1)
            event_loop_lag.set(max(0, perf_counter() - started - 0.1))

    observer = asyncio.create_task(observe_loop())
    try:
        async with cache_context(pool=pool) as cache:
            app.state.cache = cache
            yield
    finally:
        observer.cancel()
        await asyncio.gather(observer, return_exceptions=True)
        await pool.close()
