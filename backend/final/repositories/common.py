import logging
from contextlib import asynccontextmanager
from time import perf_counter

import asyncpg
from redis.exceptions import RedisError

from observability.metrics import (
    cache_requests,
    db_acquire_duration,
    db_acquire_failures,
    db_waiters,
)
from services.errors import DatabaseUnavailableError, ItemClosedError, ItemNotFoundError
from settings import pool_timeout

logger = logging.getLogger(__name__)


@asynccontextmanager
async def connection(database):
    if not hasattr(database, "acquire"):
        yield database
        return
    started = perf_counter()
    db_waiters.inc()
    try:
        conn = await database.acquire(timeout=pool_timeout())
    except (TimeoutError, OSError, asyncpg.PostgresError) as exc:
        db_acquire_failures.inc()
        raise DatabaseUnavailableError("Database pool unavailable; retry later") from exc
    finally:
        db_waiters.dec()
        db_acquire_duration.observe(perf_counter() - started)
    try:
        yield conn
    finally:
        await database.release(conn)


async def lock_item(conn, item_id):
    await conn.execute("SELECT pg_advisory_xact_lock(5006, $1)", item_id)
    await conn.execute(
        "INSERT INTO item_versions(item_id) VALUES($1) ON CONFLICT DO NOTHING", item_id
    )


async def require_open(conn, item_id, *, allow_missing=False):
    closed = await conn.fetchval("SELECT is_closed FROM advertisements WHERE id=$1", item_id)
    if closed is None and not allow_missing:
        raise ItemNotFoundError(item_id)
    if closed:
        raise ItemClosedError(item_id)


async def invalidate_cache(conn, cache, item_id, *, data_changed=False):
    generation = await conn.fetchval(
        "UPDATE item_versions SET revision=revision+$2, cache_generation=nextval('cache_generation_seq') "
        "WHERE item_id=$1 RETURNING cache_generation",
        item_id,
        int(data_changed),
    )
    try:
        await cache.invalidate(item_id, generation=str(generation))
    except RedisError:
        # The DB fence is committed with the mutation. Readers validate cached
        # generations against it, including after Redis recovers. No stale close.
        cache_requests.labels("error").inc()
        logger.warning("Cache invalidation failed; DB version fence remains authoritative")


async def invalidate_results(conn, cache, item_id):
    await invalidate_cache(conn, cache, item_id, data_changed=True)
    await conn.execute("DELETE FROM prediction_results WHERE item_id=$1", item_id)
    await conn.execute("DELETE FROM moderation_results WHERE item_id=$1", item_id)
    await conn.execute("DELETE FROM outbox WHERE key=$1 AND published_at IS NULL", str(item_id))
