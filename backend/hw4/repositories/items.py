import asyncpg

from models.prediction import PredictionRequest


class ItemsRepository:
    def __init__(self, pool: asyncpg.Pool | asyncpg.Connection):
        self.pool = pool

    async def create(
        self, *, seller_id: int, name: str, description: str,
        category: int, images_qty: int,
    ) -> int:
        return await self.pool.fetchval(
            """
            INSERT INTO items (seller_id, name, description, category, images_qty)
            VALUES ($1, $2, $3, $4, $5)
            RETURNING id
            """,
            seller_id, name, description, category, images_qty,
        )

    async def get_for_prediction(self, item_id: int) -> PredictionRequest | None:
        row = await self.pool.fetchrow(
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
