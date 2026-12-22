import asyncpg

from clients.redis import cache_context
from repositories.common import connection, invalidate_results, lock_item


class UsersRepository:
    def __init__(self, pool: asyncpg.Pool | asyncpg.Connection, cache=None):
        self.pool = pool
        self.cache = cache

    async def create(
        self,
        *,
        first_name: str,
        last_name: str,
        is_verified: bool = False,
        violations_qty: int = 0,
    ) -> int:
        return await self.pool.fetchval(
            """
            INSERT INTO users (first_name, last_name, is_verified, violations_qty)
            VALUES ($1, $2, $3, $4)
            RETURNING id
            """,
            first_name,
            last_name,
            is_verified,
            violations_qty,
        )

    async def set_verified(self, user_id, is_verified):
        async with (
            cache_context(self.cache, pool=self.pool) as cache,
            connection(self.pool) as conn,
            conn.transaction(),
        ):
            exists = await conn.fetchval("SELECT id FROM users WHERE id=$1 FOR UPDATE", user_id)
            if exists is None:
                return False
            rows = await conn.fetch(
                "SELECT id FROM advertisements WHERE seller_id=$1 ORDER BY id", user_id
            )
            for row in rows:
                await lock_item(conn, row["id"])
            await conn.execute("UPDATE users SET is_verified=$2 WHERE id=$1", user_id, is_verified)
            for row in rows:
                await invalidate_results(conn, cache, row["id"])
        return True
