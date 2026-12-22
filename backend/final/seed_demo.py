"""Add a small independent set of example records without overwriting existing data."""

import asyncio
import json
import os

import asyncpg

from clients.postgres import DEFAULT_DATABASE_URL
from repositories.items import ItemsRepository
from repositories.users import UsersRepository


async def main():
    conn = await asyncpg.connect(os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL))
    try:
        result = []
        async with conn.transaction():
            users = UsersRepository(conn)
            items = ItemsRepository(conn)
            for verified, images, expected in [
                (True, 0, True),
                (False, 0, False),
                (False, 1, True),
            ]:
                seller_id = await users.create(
                    first_name="Demo", last_name="Seller", is_verified=verified
                )
                item_id = await items.create(
                    seller_id=seller_id,
                    name="Demo item",
                    description="Homework example",
                    category=1,
                    images_qty=images,
                )
                result.append({"item_id": item_id, "expected": expected})
        print(json.dumps(result, indent=2))
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
