import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock
import pytest
from repositories.prediction import PredictionRepository
from repositories.moderation import ModerationRepository


@pytest.fixture
def doubles():
    conn, cache, compute = AsyncMock(), AsyncMock(), AsyncMock(return_value=False)
    conn.fetchval.return_value = False  # Existing open item.
    conn.fetchrow.return_value = None
    cache.get.return_value = None
    cache.generation.return_value = '7'
    @asynccontextmanager
    async def transaction():
        yield conn
    conn.transaction = MagicMock(side_effect=transaction)
    pool = MagicMock()
    pool.acquire.side_effect = transaction
    return pool, conn, cache, compute


@pytest.mark.parametrize('allowed', [True, False])
def test_cache_hit_skips_database_and_model(doubles, allowed):
    pool, conn, cache, compute = doubles
    cache.get.return_value = dict(fingerprint='fp', is_allowed=allowed)
    result = asyncio.run(PredictionRepository(pool, cache).get_or_compute(10,'item','fp',compute))
    assert result is allowed
    cache.get.assert_awaited_once_with('prediction:item:10')
    pool.acquire.assert_not_called()
    compute.assert_not_awaited()
    cache.set.assert_not_awaited()


@pytest.mark.parametrize('allowed', [True, False])
def test_miss_reads_database_and_fills_cache(doubles, allowed):
    pool, conn, cache, compute = doubles
    conn.fetchrow.return_value = dict(fingerprint='fp', is_allowed=allowed)
    assert asyncio.run(PredictionRepository(pool,cache).get_or_compute(10,'item','fp',compute)) is allowed
    compute.assert_not_awaited()
    assert conn.fetchrow.await_args.args[1:] == (10, 'item')
    cache.set.assert_awaited_once_with('prediction:item:10', item_id=10, generation='7',
                                     value=dict(fingerprint='fp', is_allowed=allowed))


def test_changed_payload_recomputes_and_persists(doubles):
    pool, conn, cache, compute = doubles
    cache.get.return_value = dict(fingerprint='old', is_allowed=True)
    conn.fetchrow.return_value = dict(fingerprint='old', is_allowed=True)
    assert asyncio.run(PredictionRepository(pool,cache).get_or_compute(10,'payload','new',compute)) is False
    compute.assert_awaited_once_with(conn)
    assert conn.execute.await_args.args[1:] == (10, 'payload', 'new', False)
    assert cache.set.await_args.kwargs['value'] == dict(fingerprint='new', is_allowed=False)


def test_failed_model_never_populates_cache(doubles):
    pool, conn, cache, compute = doubles
    compute.side_effect = RuntimeError('model failed')
    with pytest.raises(RuntimeError):
        asyncio.run(PredictionRepository(pool,cache).get_or_compute(10,'item','fp',compute))
    cache.set.assert_not_awaited()


def test_worker_savepoint_does_not_publish_uncommitted_prediction(doubles):
    pool, conn, cache, compute = doubles
    # AsyncMock invents arbitrary attributes; a real connection has no acquire.
    del conn.acquire
    assert asyncio.run(PredictionRepository(conn,cache).get_or_compute(10,'item','fp',compute)) is False
    cache.set.assert_not_awaited()


def test_task_cache_hit_skips_database(doubles):
    pool, conn, cache, compute = doubles
    result = dict(task_id=4,status='completed',is_violation=False,error_message=None)
    cache.get.return_value = result
    assert asyncio.run(ModerationRepository(pool,cache).get_result(4)) == result
    cache.get.assert_awaited_once_with('task:4')
    pool.acquire.assert_not_called()


@pytest.mark.parametrize(('status','ttl'), [('pending',2),('completed',300),('failed',300)])
def test_task_miss_reads_database_and_caches_with_status_ttl(doubles,status,ttl):
    pool, conn, cache, compute = doubles
    conn.fetchval.return_value = 10
    result = dict(task_id=4,status=status,is_violation=False,error_message=None)
    conn.fetchrow.return_value = result
    assert asyncio.run(ModerationRepository(pool,cache).get_result(4)) == result
    cache.set.assert_awaited_once_with('task:4',item_id=10,generation='7',value=result,ttl=ttl)


def test_close_invalidates_cache_and_deletes_all_saved_results(doubles):
    from repositories.items import ItemsRepository
    pool, conn, cache, compute = doubles
    conn.fetchval.return_value = 10
    assert asyncio.run(ItemsRepository(pool,cache).close(10)) == dict(item_id=10,is_closed=True)
    cache.invalidate.assert_awaited_once_with(10)
    sql = [call.args[0] for call in conn.execute.await_args_list]
    assert any('DELETE FROM prediction_results' in query for query in sql)
    assert any('DELETE FROM moderation_results' in query for query in sql)
    assert any('DELETE FROM outbox' in query for query in sql)
    for call in conn.execute.await_args_list:
        assert call.args[1] in (10,'10')


def test_redis_read_outage_uses_database_without_unsafe_fill(doubles):
    from redis.exceptions import ConnectionError
    pool, conn, cache, compute = doubles
    conn.fetchrow.return_value = dict(fingerprint='fp',is_allowed=False)
    cache.generation.side_effect = ConnectionError('offline')
    assert asyncio.run(PredictionRepository(pool,cache).get_or_compute(10,'item','fp',compute)) is False
    cache.set.assert_not_awaited()
    compute.assert_not_awaited()


def test_storage_read_and_fill_errors_do_not_mask_database_result():
    from redis.exceptions import ConnectionError
    from storage.redis import PredictionStorage
    client=AsyncMock()
    client.eval.side_effect=ConnectionError('offline')
    cache=PredictionStorage(client,prefix='unit')
    assert asyncio.run(cache.get('key')) is None
    assert asyncio.run(cache.set('key',item_id=1,generation='0',value=False)) is False
    with pytest.raises(ConnectionError):
        asyncio.run(cache.invalidate(1))
