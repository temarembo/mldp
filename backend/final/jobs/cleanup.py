"""Prune completed delivery metadata in bounded batches on a schedule."""

import asyncio
import logging
import os

from clients.postgres import open_pool
from observability.tracing import configure_logging
from repositories.common import connection

# Separate from item locks. PostgreSQL releases this on commit, rollback or crash.
LOCK = (5007, 1)
BATCH_SIZE = 5000
logger = logging.getLogger(__name__)


async def prune(pool, retention_days, batch_size=BATCH_SIZE):
    if retention_days < 1 or batch_size < 1:
        raise ValueError("Retention days and batch size must be positive")
    async with connection(pool) as conn, conn.transaction():
        if not await conn.fetchval("SELECT pg_try_advisory_xact_lock($1,$2)", *LOCK):
            return None
        counts = {}
        # A NULL published_at never qualifies. Use delivery time, not enqueue time.
        for table, field in (("outbox", "published_at"), ("processed_events", "processed_at")):
            counts[table] = await conn.fetchval(
                f"""
                WITH expired AS (
                    SELECT event_id FROM {table}
                    WHERE {field} < now() - make_interval(days => $1)
                    ORDER BY {field}, event_id LIMIT $2 FOR UPDATE SKIP LOCKED
                ), removed AS (
                    DELETE FROM {table} USING expired
                    WHERE {table}.event_id = expired.event_id RETURNING 1
                )
                SELECT count(*) FROM removed
            """,
                retention_days,
                batch_size,
            )
        return counts


async def main():
    days = int(os.getenv("EVENT_RETENTION_DAYS", "14"))
    pool = await open_pool()
    try:
        counts = await prune(pool, days)
        if counts is None:
            logger.info("cleanup.skipped")
        else:
            logger.info("cleanup.completed %s", counts)
    finally:
        await pool.close()


if __name__ == "__main__":
    configure_logging()
    try:
        asyncio.run(main())
    except Exception:
        logger.exception("cleanup.failed")
        raise SystemExit(1)
