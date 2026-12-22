import asyncio

import pytest

from clients.redis import PENDING_TTL, RESULT_TTL, cache_context

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("value", [True, False, {"status": "pending", "is_violation": None}])
def test_real_redis_read_write_delete(value):
    async def check():
        async with cache_context() as cache:
            assert await cache.get("example") is None
            assert await cache.set("example", item_id=10, generation="0", value=value)
            assert await cache.get("example") == value
            assert 0 < await cache.client.ttl(cache.key("example")) <= RESULT_TTL
            await cache.delete("example")
            assert await cache.get("example") is None

    asyncio.run(check())


def test_real_redis_ttl_expiration():
    async def check():
        async with cache_context() as cache:
            await cache.set("short", item_id=10, generation="0", value=False, ttl=1)
            assert await cache.get("short") is False
            assert 0 < await cache.client.pttl(cache.key("short")) <= 1000
            # Redis runs in a VM; use its expiry state rather than a 50 ms host-clock margin.
            async with asyncio.timeout(5):
                while await cache.client.exists(cache.key("short")):
                    await asyncio.sleep(0.1)
            assert await cache.get("short") is None

    asyncio.run(check())


def test_invalidation_removes_every_source_and_rejects_late_fill():
    async def check():
        async with cache_context() as cache:
            for key in ["prediction:item:10", "prediction:payload:10", "task:1"]:
                await cache.set(key, item_id=10, generation="0", value=False)
            await cache.set("task:2", item_id=11, generation="0", value=True)
            await cache.invalidate(10)
            assert await cache.generation(10) == "1"
            for key in ["prediction:item:10", "prediction:payload:10", "task:1"]:
                assert await cache.get(key) is None
            assert await cache.get("task:2") is True
            assert not await cache.set("task:1", item_id=10, generation="0", value=True)
            assert await cache.get("task:1") is None
            assert await cache.set("task:1", item_id=10, generation="1", value=False)
            assert await cache.get("task:1") is False

    asyncio.run(check())


def test_pending_write_does_not_shorten_invalidation_index():
    async def check():
        async with cache_context() as cache:
            await cache.set("done", item_id=10, generation="0", value=True)
            await cache.set("pending", item_id=10, generation="0", value=False, ttl=PENDING_TTL)
            assert await cache.client.ttl(cache.key("index:10")) > RESULT_TTL
            await cache.invalidate(10)
            assert await cache.get("done") is None

    asyncio.run(check())


def test_corrupt_or_old_generation_entry_is_a_miss():
    async def check():
        async with cache_context() as cache:
            await cache.client.set(cache.key("broken"), "not json")
            assert await cache.get("broken") is None
            await cache.client.set(cache.key("missing-value"), '{"item_id":10,"generation":"0"}')
            assert await cache.get("missing-value") is None
            await cache.set("old", item_id=10, generation="0", value=True)
            raw = await cache.client.get(cache.key("old"))
            await cache.invalidate(10)
            await cache.client.set(cache.key("old"), raw)
            assert await cache.get("old") is None

    asyncio.run(check())
