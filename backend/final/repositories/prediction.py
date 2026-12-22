from repositories.common import connection, lock_item, require_open
from repositories.items import ItemsRepository
from services.errors import ConcurrentUpdateError


class PredictionRepository:
    def __init__(self, pool, cache):
        self.pool = pool
        self.cache = cache

    async def get_or_compute(self, item_id, source, fingerprint, compute, load=None):
        key = f"prediction:{source}:{item_id}"
        cached = await self.cache.get(key)
        if cached is not None and cached["fingerprint"] == fingerprint:
            return cached["is_allowed"]
        async with connection(self.pool) as conn, conn.transaction():
            await lock_item(conn, item_id)
            await require_open(conn, item_id, allow_missing=(source == "payload"))
            revision = await conn.fetchval(
                "SELECT revision FROM item_versions WHERE item_id=$1", item_id
            )
            row = await conn.fetchrow(
                "SELECT fingerprint, is_allowed FROM prediction_results WHERE item_id=$1 AND source=$2",
                item_id,
                source,
            )
            saved = row is not None and row["fingerprint"] == fingerprint
            snapshot = None
            if not saved and source == "item":
                snapshot = (
                    await load(conn)
                    if load is not None
                    else await ItemsRepository(conn).get_for_prediction(item_id)
                )
            if saved:
                allowed = row["is_allowed"]
        if not saved:
            # No borrowed connection or transaction survives this await.
            allowed = await compute(snapshot)
        async with connection(self.pool) as conn, conn.transaction():
            await lock_item(conn, item_id)
            await require_open(conn, item_id, allow_missing=(source == "payload"))
            current = await conn.fetchval(
                "SELECT revision FROM item_versions WHERE item_id=$1", item_id
            )
            if current != revision:
                raise ConcurrentUpdateError("Item changed during prediction; retry request")
            if not saved:
                await conn.execute(
                    """INSERT INTO prediction_results(item_id,source,fingerprint,is_allowed) VALUES($1,$2,$3,$4)
                       ON CONFLICT(item_id,source) DO UPDATE SET fingerprint=EXCLUDED.fingerprint,
                       is_allowed=EXCLUDED.is_allowed,created_at=now()""",
                    item_id,
                    source,
                    fingerprint,
                    allowed,
                )
            generation = await conn.fetchval(
                "SELECT cache_generation FROM item_versions WHERE item_id=$1", item_id
            )
        await self.cache.set(
            key,
            item_id=item_id,
            generation=str(generation),
            value={"fingerprint": fingerprint, "is_allowed": allowed},
        )
        return allowed
