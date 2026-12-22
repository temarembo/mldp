"""Create a repeatable, isolated load fixture; never truncate unrelated records."""

import argparse
import asyncio
import json
from pathlib import Path

from clients.postgres import open_pool
from repositories.common import connection


async def seed(count):
    pool = await open_pool()
    try:
        async with connection(pool) as conn, conn.transaction():
            await conn.execute(
                "CREATE TABLE IF NOT EXISTS load_items(item_id INTEGER PRIMARY KEY REFERENCES advertisements(id))"
            )
            ids = [
                row["item_id"]
                for row in await conn.fetch("SELECT item_id FROM load_items ORDER BY item_id")
            ]
            if len(ids) != count:
                if ids:
                    raise RuntimeError(
                        "Existing load fixture has another size; choose a fresh homework database"
                    )
                seller_id = await conn.fetchval(
                    "INSERT INTO users(first_name,last_name) VALUES('Load','Fixture') RETURNING id"
                )
                rows = await conn.fetch(
                    """INSERT INTO advertisements(seller_id,name,description,category,images_qty)
                       SELECT $1,'Load item','Synthetic fixture',1,n%2 FROM generate_series(1,$2) n RETURNING id""",
                    seller_id,
                    count,
                )
                ids = sorted(row["id"] for row in rows)
                await conn.executemany(
                    "INSERT INTO load_items(item_id) VALUES($1)", [(i,) for i in ids]
                )
            await conn.executemany(
                "INSERT INTO item_versions(item_id) VALUES($1) ON CONFLICT DO NOTHING",
                [(i,) for i in ids],
            )
        path = Path(__file__).resolve().parents[1] / "load/items.json"
        path.write_text(json.dumps(ids) + "\n")
        print(json.dumps({"count": len(ids), "first": ids[0], "last": ids[-1], "file": str(path)}))
    finally:
        await pool.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=1000)
    args = parser.parse_args()
    if args.count < 1:
        parser.error("count must be positive")
    asyncio.run(seed(args.count))
