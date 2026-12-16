import os
from contextlib import asynccontextmanager

import asyncpg
from fastapi import FastAPI

from storage.redis import cache_context

DEFAULT_DATABASE_URL = "postgresql://postgres:postgres@127.0.0.1:5437/hw5"


async def open_pool():
    return await asyncpg.create_pool(
        os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL),
        min_size=1, max_size=5, timeout=5, command_timeout=20,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool = await open_pool()
    app.state.db_pool = pool
    try:
        async with cache_context() as cache:
            app.state.cache = cache
            yield
    finally:
        await pool.close()
