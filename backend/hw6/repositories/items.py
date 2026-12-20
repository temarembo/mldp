import asyncpg

from models.prediction import PredictionRequest
from repositories.common import connection as acquire_connection
from repositories.common import invalidate_results, lock_item, require_open
from services.errors import ItemNotFoundError
from storage.redis import cache_context


class ItemsRepository:
    def __init__(self, pool: asyncpg.Pool | asyncpg.Connection, cache=None):
        self.pool = pool
        self.cache = cache

    async def create(
        self, *, seller_id: int, name: str, description: str,
        category: int, images_qty: int,
    ) -> int:
        async with acquire_connection(self.pool) as conn:
            async with conn.transaction():
                await conn.fetchval('SELECT id FROM users WHERE id=$1 FOR KEY SHARE', seller_id)
                return await conn.fetchval(
                    """INSERT INTO items (seller_id, name, description, category, images_qty)
                       VALUES ($1, $2, $3, $4, $5) RETURNING id""",
                    seller_id, name, description, category, images_qty,
                )

    async def get_for_prediction(self, item_id: int, *, connection=None) -> PredictionRequest | None:
        row = await (connection if connection is not None else self.pool).fetchrow(
            """
            SELECT i.id AS item_id, i.seller_id, i.name, i.description,
                   i.category, i.images_qty, u.is_verified AS is_verified_seller
            FROM items AS i
            JOIN users AS u ON u.id = i.seller_id
            WHERE i.id = $1
            """,
            item_id,
        )
        return PredictionRequest(**dict(row)) if row is not None else None

    async def close(self, item_id):
        async with cache_context(self.cache, pool=self.pool) as cache, acquire_connection(self.pool) as conn:
            async with conn.transaction():
                await lock_item(conn, item_id)
                row = await conn.fetchval(
                    'UPDATE items SET is_closed=TRUE WHERE id=$1 RETURNING id', item_id,
                )
                if row is None:
                    raise ItemNotFoundError(item_id)
                await invalidate_results(conn, cache, item_id)
        return dict(item_id=item_id, is_closed=True)

    async def update(self, item_id, *, name, description, category, images_qty):
        async with cache_context(self.cache, pool=self.pool) as cache, acquire_connection(self.pool) as conn:
            async with conn.transaction():
                await lock_item(conn, item_id)
                await require_open(conn, item_id)
                await conn.execute(
                    'UPDATE items SET name=$2, description=$3, category=$4, images_qty=$5 WHERE id=$1',
                    item_id, name, description, category, images_qty,
                )
                await invalidate_results(conn, cache, item_id)
