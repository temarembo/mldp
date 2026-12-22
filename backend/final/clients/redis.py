"""Redis stores disposable copies; PostgreSQL remains the source of truth."""

import json
import logging
import os
from contextlib import asynccontextmanager

from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

from observability.metrics import cache_requests

logger = logging.getLogger(__name__)
# Five minutes limits memory/staleness after changes outside our repositories.
# Normal application writes invalidate immediately. Pending jobs live only two
# seconds, so polling stays fresh even if a worker crashes during finalization.
RESULT_TTL = 300
PENDING_TTL = 2

# GET and generation validation must be atomic with invalidation.
READ = """
local raw = redis.call('GET', KEYS[1])
if not raw then return false end
local ok, entry = pcall(cjson.decode, raw)
if not ok or not entry.item_id or not entry.generation then return false end
local current = redis.call('GET', ARGV[1] .. ':generation:' .. entry.item_id) or '0'
if current ~= entry.generation then return false end
return raw
"""
WRITE = """
local current = redis.call('GET', KEYS[2]) or '0'
if tonumber(current) > tonumber(ARGV[1]) then return 0 end
redis.call('SET', KEYS[2], ARGV[1])
redis.call('SET', KEYS[1], ARGV[2], 'EX', ARGV[3])
redis.call('SADD', KEYS[3], KEYS[1])
-- A short pending entry must not shorten the index lifetime of a finished one.
redis.call('EXPIRE', KEYS[3], ARGV[4])
return 1
"""
INVALIDATE = """
redis.call('INCR', KEYS[1])
local members = redis.call('SMEMBERS', KEYS[2])
for _, key in ipairs(members) do redis.call('DEL', key) end
redis.call('DEL', KEYS[2])
return #members
"""


class PredictionStorage:
    def __init__(self, client, prefix=None, pool=None):
        self.pool = pool
        self.client = client
        self.prefix = prefix or os.getenv("REDIS_PREFIX", "mldp:final")

    def key(self, key):
        return f"{self.prefix}:{key}"

    async def get(self, key):
        try:
            raw = await self.client.eval(READ, 1, self.key(key), self.prefix)
            entry = json.loads(raw) if raw else None
            if entry is not None and (not isinstance(entry, dict) or "value" not in entry):
                raise ValueError("Malformed cache entry")
        except (RedisError, ValueError, KeyError, TypeError):
            cache_requests.labels("error").inc()
            logger.warning("Cache read failed; using PostgreSQL")
            return None
        if entry is not None and self.pool is not None:
            from repositories.common import connection

            async with connection(self.pool) as conn:
                current = await conn.fetchval(
                    "SELECT cache_generation FROM item_versions WHERE item_id=$1",
                    entry["item_id"],
                )
            if str(current or 0) != entry["generation"]:
                entry = None
        cache_requests.labels("hit" if entry is not None else "miss").inc()
        return entry["value"] if entry is not None else None

    async def generation(self, item_id):
        try:
            value = await self.client.get(self.key(f"generation:{item_id}"))
            return value.decode() if isinstance(value, bytes) else (value or "0")
        except RedisError:
            cache_requests.labels("error").inc()
            logger.warning("Cache generation read failed")
            return None

    async def set(self, key, *, item_id, generation, value, ttl=RESULT_TTL):
        if generation is None:
            return False
        entry = json.dumps({"item_id": item_id, "generation": str(generation), "value": value})
        try:
            return bool(
                await self.client.eval(
                    WRITE,
                    3,
                    self.key(key),
                    self.key(f"generation:{item_id}"),
                    self.key(f"index:{item_id}"),
                    str(generation),
                    entry,
                    ttl,
                    RESULT_TTL + 60,
                )
            )
        except RedisError:
            # This copy is written AFTER commit. Failure cannot lose the DB result.
            cache_requests.labels("error").inc()
            logger.warning("Cache fill failed; PostgreSQL result remains available")
            return False

    async def delete(self, key):
        try:
            await self.client.delete(self.key(key))
            return True
        except RedisError:
            cache_requests.labels("error").inc()
            logger.warning("Cache delete failed")
            return False

    async def invalidate(self, item_id, generation=None):
        try:
            if generation is None:
                await self.client.eval(
                    INVALIDATE, 2, self.key(f"generation:{item_id}"), self.key(f"index:{item_id}")
                )
            else:
                await self.client.eval(
                    """local current=redis.call('GET',KEYS[1]) or '0'
                       if tonumber(ARGV[1]) > tonumber(current) then redis.call('SET',KEYS[1],ARGV[1]) end
                       local members=redis.call('SMEMBERS',KEYS[2])
                       for _, key in ipairs(members) do redis.call('DEL',key) end
                       redis.call('DEL',KEYS[2])""",
                    2,
                    self.key(f"generation:{item_id}"),
                    self.key(f"index:{item_id}"),
                    generation,
                )
            return True
        except RedisError:
            cache_requests.labels("error").inc()
            logger.warning("Cache invalidation failed; using DB fence")
            return False


@asynccontextmanager
async def cache_context(cache=None, pool=None):
    if cache is not None:
        yield cache
        return
    client = Redis.from_url(
        os.getenv("REDIS_URL", "redis://127.0.0.1:6381/0"),
        socket_connect_timeout=0.15,
        socket_timeout=0.15,
        retry=Retry(NoBackoff(), 0),
    )
    try:
        yield PredictionStorage(client, pool=pool)
    finally:
        await client.aclose()
