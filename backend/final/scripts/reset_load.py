"""Clear only load-test decisions and their cached copies between runs."""

import asyncio

from clients.postgres import open_pool
from clients.redis import cache_context
from repositories.common import connection


async def clear():
    pool = await open_pool()
    try:
        async with connection(pool) as conn, conn.transaction(), cache_context() as cache:
            await conn.execute("""
                DELETE FROM prediction_results WHERE source='item'
                AND item_id IN (SELECT item_id FROM load_items)
            """)
            ids = await conn.fetch("SELECT item_id FROM load_items")
            keys = [cache.key(f"prediction:item:{row['item_id']}") for row in ids]
            if keys:
                await cache.client.delete(*keys)
    finally:
        await pool.close()


if __name__ == "__main__":
    asyncio.run(clear())
