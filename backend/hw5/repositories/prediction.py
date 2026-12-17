from redis.exceptions import RedisError
from repositories.common import connection, lock_item, require_open


class PredictionRepository:
    def __init__(self, pool, cache):
        self.pool = pool
        self.cache = cache

    async def get_or_compute(self, item_id, source, fingerprint, compute):
        key = f'prediction:{source}:{item_id}'
        cached = await self.cache.get(key)
        if cached is not None and cached['fingerprint'] == fingerprint:
            return cached['is_allowed']  # False is also a cache hit.
        async with connection(self.pool) as conn:
            async with conn.transaction():
                await lock_item(conn, item_id)
                await require_open(conn, item_id, allow_missing=(source == 'payload'))
                try:
                    generation = await self.cache.generation(item_id)
                except RedisError:
                    generation = None  # Read-through fallback; mutations still require Redis.
                row = await conn.fetchrow(
                    'SELECT fingerprint, is_allowed FROM prediction_results WHERE item_id=$1 AND source=$2',
                    item_id, source,
                )
                if row is not None and row['fingerprint'] == fingerprint:
                    allowed = row['is_allowed']
                else:
                    allowed = await compute(conn)
                    await conn.execute(
                        """INSERT INTO prediction_results (item_id, source, fingerprint, is_allowed)
                           VALUES ($1,$2,$3,$4) ON CONFLICT (item_id,source) DO UPDATE
                           SET fingerprint=EXCLUDED.fingerprint, is_allowed=EXCLUDED.is_allowed,
                               created_at=now()""", item_id, source, fingerprint, allowed,
                    )
        # A worker supplies its transaction's connection. A nested savepoint is
        # NOT a commit, so do not expose its provisional result in Redis.
        if hasattr(self.pool, 'acquire') and generation is not None:
            await self.cache.set(key, item_id=item_id, generation=generation,
                                 value=dict(fingerprint=fingerprint, is_allowed=allowed))
        return allowed
