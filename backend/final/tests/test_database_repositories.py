import asyncio
from unittest.mock import AsyncMock

import asyncpg
import pytest

from repositories.items import ItemsRepository
from repositories.users import UsersRepository


@pytest.mark.integration
def test_create_user_and_item_and_read_prediction_data(run_database):
    async def operation(pool):
        seller_id = await UsersRepository(pool).create(
            first_name="Анна",
            last_name="Петрова",
            is_verified=True,
            violations_qty=3,
        )
        user = await pool.fetchrow("SELECT * FROM users WHERE id=$1", seller_id)
        assert dict(user) == {
            "id": seller_id,
            "first_name": "Анна",
            "last_name": "Петрова",
            "is_verified": True,
            "violations_qty": 3,
        }
        items = ItemsRepository(pool)
        item_id = await items.create(
            seller_id=seller_id, name="Книга", description="Учебник", category=7, images_qty=0
        )
        ad = await items.get_for_prediction(item_id)
        assert ad.model_dump() == {
            "item_id": item_id,
            "seller_id": seller_id,
            "name": "Книга",
            "description": "Учебник",
            "category": 7,
            "images_qty": 0,
            "is_verified_seller": True,
        }
        assert await items.get_for_prediction(item_id + 1) is None

    run_database(operation)


@pytest.mark.integration
def test_user_defaults_and_multiple_items(run_database):
    async def operation(pool):
        users = UsersRepository(pool)
        seller_id = await users.create(first_name="A", last_name="B")
        other_seller_id = await users.create(first_name="C", last_name="D", is_verified=True)
        row = await pool.fetchrow("SELECT * FROM users WHERE id=$1", seller_id)
        assert row["is_verified"] is False
        assert row["violations_qty"] == 0
        items = ItemsRepository(pool)
        ids = [
            await items.create(
                seller_id=owner, name="same", description="", category=1, images_qty=0
            )
            for owner in (seller_id, seller_id, other_seller_id)
        ]
        assert len(set(ids)) == 3
        assert (await items.get_for_prediction(ids[0])).seller_id == seller_id
        assert (await items.get_for_prediction(ids[2])).is_verified_seller is True

    run_database(operation)


@pytest.mark.integration
@pytest.mark.parametrize("invalid", ["images_qty", "violations_qty", "seller_id"])
def test_database_rejects_negative_counts_and_unknown_seller(run_database, invalid):
    async def operation(pool):
        users = UsersRepository(pool)
        if invalid == "violations_qty":
            with pytest.raises(asyncpg.CheckViolationError):
                await users.create(first_name="A", last_name="B", violations_qty=-1)
            assert await pool.fetchval("SELECT count(*) FROM users") == 0
        else:
            seller_id = await users.create(first_name="A", last_name="B")
            error = (
                asyncpg.CheckViolationError
                if invalid == "images_qty"
                else asyncpg.ForeignKeyViolationError
            )
            with pytest.raises(error):
                await ItemsRepository(pool).create(
                    seller_id=seller_id if invalid == "images_qty" else seller_id + 1,
                    name="A",
                    description="B",
                    category=1,
                    images_qty=-1 if invalid == "images_qty" else 0,
                )
            assert await pool.fetchval("SELECT count(*) FROM advertisements") == 0

    run_database(operation)


def test_prediction_data_uses_one_parameterized_query():
    pool = AsyncMock()
    pool.fetchrow.return_value = {
        "item_id": 42,
        "seller_id": 7,
        "name": "A",
        "description": "B",
        "category": 1,
        "images_qty": 0,
        "is_verified_seller": True,
    }
    ad = asyncio.run(ItemsRepository(pool).get_for_prediction(42))
    assert ad.item_id == 42
    assert ad.is_verified_seller is True
    pool.fetchrow.assert_awaited_once()
    sql, item_id = pool.fetchrow.await_args.args
    assert "JOIN users" in sql
    assert "WHERE i.id = $1" in sql
    assert item_id == 42
