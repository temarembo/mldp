import os

import asyncpg

from observability.metrics import db_in_use

DEFAULT_DATABASE_URL = "postgresql://postgres:postgres@127.0.0.1:5439/final"


async def open_pool():
    pool = await asyncpg.create_pool(
        os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL),
        min_size=0,
        max_size=int(os.getenv("DB_POOL_MAX_SIZE", "5")),
        timeout=1,
        command_timeout=1,
    )
    db_in_use.set_function(lambda: pool.get_size() - pool.get_idle_size())
    return pool
