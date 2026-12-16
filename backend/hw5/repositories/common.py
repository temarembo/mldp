from contextlib import asynccontextmanager

from services.errors import ItemClosedError, ItemNotFoundError


@asynccontextmanager
async def connection(database):
    if hasattr(database, 'acquire'):
        async with database.acquire() as conn:
            yield conn
    else:
        yield database


async def lock_item(conn, item_id):
    # Same lock order for predictions, close, task creation and worker writes.
    # Advisory locks also cover /predict IDs not yet present in items.
    await conn.execute('SELECT pg_advisory_xact_lock(5005, $1)', item_id)


async def require_open(conn, item_id, *, allow_missing=False):
    closed = await conn.fetchval('SELECT is_closed FROM items WHERE id=$1', item_id)
    if closed is None and not allow_missing:
        raise ItemNotFoundError(item_id)
    if closed:
        raise ItemClosedError(item_id)


async def invalidate_results(conn, cache, item_id):
    await cache.invalidate(item_id)
    await conn.execute('DELETE FROM prediction_results WHERE item_id=$1', item_id)
    await conn.execute('DELETE FROM moderation_results WHERE item_id=$1', item_id)
    await conn.execute("DELETE FROM outbox WHERE key=$1 AND published_at IS NULL", str(item_id))
