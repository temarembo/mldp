import os
from contextlib import asynccontextmanager

import asyncpg
from fastapi import FastAPI

DEFAULT_DATABASE_URL = "postgresql://postgres:postgres@127.0.0.1:5435/hw"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Each worker owns a pool in its event loop; importing the app opens no connections.
    pool = await asyncpg.create_pool(
        os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL),
        min_size=1,
        max_size=5,
        timeout=5,
        command_timeout=5,
    )
    app.state.db_pool = pool
    try:
        yield
    finally:
        await pool.close()
