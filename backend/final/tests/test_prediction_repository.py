import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest

from repositories.moderation import ModerationRepository
from repositories.prediction import PredictionRepository


@pytest.fixture
def doubles():
    conn, cache, compute = AsyncMock(), AsyncMock(), AsyncMock(return_value=False)

    async def fetchval(sql, *args):
        if "revision FROM" in sql:
            return 0
        if "cache_generation FROM" in sql:
            return 7
        if "UPDATE item_versions" in sql:
            return 8
        if "SELECT item_id FROM moderation_results" in sql:
            return 10
        return False

    conn.fetchval.side_effect = fetchval
    conn.fetchrow.return_value = None
    cache.get.return_value = None
    cache.generation.return_value = "7"

    @asynccontextmanager
    async def transaction():
        yield conn

    conn.transaction = MagicMock(side_effect=transaction)
    pool = MagicMock()
    pool.acquire = AsyncMock(return_value=conn)
    pool.release = AsyncMock()
    return pool, conn, cache, compute


@pytest.mark.parametrize("allowed", [True, False])
def test_cache_hit_skips_database_and_model(doubles, allowed):
    pool, _conn, cache, compute = doubles
    cache.get.return_value = {"fingerprint": "fp", "is_allowed": allowed}
    result = asyncio.run(
        PredictionRepository(pool, cache).get_or_compute(10, "item", "fp", compute)
    )
    assert result is allowed
    cache.get.assert_awaited_once_with("prediction:item:10")
    pool.acquire.assert_not_called()
    compute.assert_not_awaited()
    cache.set.assert_not_awaited()


@pytest.mark.parametrize("allowed", [True, False])
def test_miss_reads_database_and_fills_cache(doubles, allowed):
    pool, conn, cache, compute = doubles
    conn.fetchrow.return_value = {"fingerprint": "fp", "is_allowed": allowed}
    assert (
        asyncio.run(PredictionRepository(pool, cache).get_or_compute(10, "item", "fp", compute))
        is allowed
    )
    compute.assert_not_awaited()
    assert conn.fetchrow.await_args.args[1:] == (10, "item")
    cache.set.assert_awaited_once_with(
        "prediction:item:10",
        item_id=10,
        generation="7",
        value={"fingerprint": "fp", "is_allowed": allowed},
    )


def test_changed_payload_recomputes_and_persists(doubles):
    pool, conn, cache, compute = doubles
    cache.get.return_value = {"fingerprint": "old", "is_allowed": True}
    conn.fetchrow.return_value = {"fingerprint": "old", "is_allowed": True}
    assert (
        asyncio.run(PredictionRepository(pool, cache).get_or_compute(10, "payload", "new", compute))
        is False
    )
    compute.assert_awaited_once_with(None)
    assert conn.execute.await_args.args[1:] == (10, "payload", "new", False)
    assert cache.set.await_args.kwargs["value"] == {"fingerprint": "new", "is_allowed": False}


def test_failed_model_never_populates_cache(doubles):
    pool, _conn, cache, compute = doubles
    compute.side_effect = RuntimeError("model failed")
    with pytest.raises(RuntimeError):
        asyncio.run(PredictionRepository(pool, cache).get_or_compute(10, "item", "fp", compute))
    cache.set.assert_not_awaited()


def test_model_wait_does_not_hold_pool_connection(doubles):
    pool, _conn, cache, compute = doubles

    async def evaluate(snapshot):
        assert pool.acquire.await_count == pool.release.await_count
        return False

    compute.side_effect = evaluate
    assert (
        asyncio.run(PredictionRepository(pool, cache).get_or_compute(10, "payload", "fp", compute))
        is False
    )
    assert pool.acquire.await_count == pool.release.await_count == 2
    cache.set.assert_awaited_once()


def test_task_cache_hit_skips_database(doubles):
    pool, _conn, cache, _compute = doubles
    result = {"task_id": 4, "status": "completed", "is_violation": False, "error_message": None}
    cache.get.return_value = result
    assert asyncio.run(ModerationRepository(pool, cache).get_result(4)) == result
    cache.get.assert_awaited_once_with("task:4")
    pool.acquire.assert_not_called()


@pytest.mark.parametrize(("status", "ttl"), [("pending", 2), ("completed", 300), ("failed", 300)])
def test_task_miss_reads_database_and_caches_with_status_ttl(doubles, status, ttl):
    pool, conn, cache, _compute = doubles
    result = {"task_id": 4, "status": status, "is_violation": False, "error_message": None}
    conn.fetchrow.return_value = result
    assert asyncio.run(ModerationRepository(pool, cache).get_result(4)) == result
    cache.set.assert_awaited_once_with("task:4", item_id=10, generation="7", value=result, ttl=ttl)


def test_close_invalidates_cache_and_deletes_all_saved_results(doubles):
    from repositories.items import ItemsRepository

    pool, conn, cache, _compute = doubles
    assert asyncio.run(ItemsRepository(pool, cache).close(10)) == {"item_id": 10, "is_closed": True}
    cache.invalidate.assert_awaited_once_with(10, generation="8")
    sql = [call.args[0] for call in conn.execute.await_args_list]
    assert any("DELETE FROM prediction_results" in query for query in sql)
    assert any("DELETE FROM moderation_results" in query for query in sql)
    assert any("DELETE FROM outbox" in query for query in sql)
    for call in conn.execute.await_args_list:
        assert call.args[1] in (10, "10")


def test_cache_write_failure_keeps_database_result(doubles):
    pool, conn, cache, compute = doubles
    conn.fetchrow.return_value = {"fingerprint": "fp", "is_allowed": False}
    cache.set.return_value = False
    assert (
        asyncio.run(PredictionRepository(pool, cache).get_or_compute(10, "item", "fp", compute))
        is False
    )
    compute.assert_not_awaited()


def test_storage_read_and_fill_errors_do_not_mask_database_result():
    from redis.exceptions import ConnectionError

    from clients.redis import PredictionStorage

    client = AsyncMock()
    client.eval.side_effect = ConnectionError("offline")
    cache = PredictionStorage(client, prefix="unit")
    assert asyncio.run(cache.get("key")) is None
    assert asyncio.run(cache.set("key", item_id=1, generation="0", value=False)) is False
    assert asyncio.run(cache.invalidate(1)) is False
