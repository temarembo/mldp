import os
import asyncio
from time import perf_counter
from observability.metrics import event_loop_lag, db_in_use
from settings import model_settings
from contextlib import asynccontextmanager

import asyncpg
from fastapi import FastAPI

from storage.redis import cache_context

DEFAULT_DATABASE_URL = "postgresql://postgres:postgres@127.0.0.1:5438/hw6"


async def open_pool():
    pool = await asyncpg.create_pool(
        os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL),
        min_size=0, max_size=int(os.getenv("DB_POOL_MAX_SIZE", "5")), timeout=1, command_timeout=1,
    )
    db_in_use.set_function(lambda: pool.get_size()-pool.get_idle_size())
    return pool


@asynccontextmanager
async def lifespan(app: FastAPI):
    model_settings()
    pool = await open_pool()
    app.state.db_pool = pool
    async def observe_loop():
        while True:
            started=perf_counter()
            await asyncio.sleep(.1)
            event_loop_lag.set(max(0,perf_counter()-started-.1))
    observer=asyncio.create_task(observe_loop())
    try:
        async with cache_context(pool=pool) as cache:
            app.state.cache = cache
            yield
    finally:
        observer.cancel()
        await asyncio.gather(observer,return_exceptions=True)
        await pool.close()
