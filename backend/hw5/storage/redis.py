"""Redis stores disposable copies; PostgreSQL remains the source of truth."""
import json
import logging
import os
from contextlib import asynccontextmanager

from redis.asyncio import Redis
from redis.exceptions import RedisError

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
if current ~= ARGV[1] then return 0 end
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
    def __init__(self, client, prefix=None):
        self.client = client
        self.prefix = prefix or os.getenv('REDIS_PREFIX', 'mldp:hw5')

    def key(self, key):
        return f'{self.prefix}:{key}'

    async def get(self, key):
        try:
            raw = await self.client.eval(READ, 1, self.key(key), self.prefix)
            return json.loads(raw)['value'] if raw else None
        except (RedisError, ValueError, KeyError, TypeError):
            logger.warning('Cache read failed; using PostgreSQL')
            return None

    async def generation(self, item_id):
        # Required on cache fills/writes: never silently assume a generation
        # when Redis is unavailable, or we might publish stale data later.
        value = await self.client.get(self.key(f'generation:{item_id}'))
        return value.decode() if isinstance(value, bytes) else (value or '0')

    async def set(self, key, *, item_id, generation, value, ttl=RESULT_TTL):
        entry = json.dumps(dict(item_id=item_id, generation=str(generation), value=value))
        try:
            return bool(await self.client.eval(
                WRITE, 3, self.key(key), self.key(f'generation:{item_id}'),
                self.key(f'index:{item_id}'), str(generation), entry, ttl, RESULT_TTL + 60,
            ))
        except RedisError:
            # This copy is written AFTER commit. Failure cannot lose the DB result.
            logger.warning('Cache fill failed; PostgreSQL result remains available')
            return False

    async def delete(self, key):
        await self.client.delete(self.key(key))

    async def invalidate(self, item_id):
        # Generation keys deliberately have no TTL: an arbitrarily late fill
        # captured before close/update must stay invalid forever.
        # Errors propagate: mutations roll back instead of acknowledging a
        # change while continuing to serve stale cache entries.
        await self.client.eval(INVALIDATE, 2, self.key(f'generation:{item_id}'),
                               self.key(f'index:{item_id}'))


@asynccontextmanager
async def cache_context(cache=None):
    if cache is not None:
        yield cache
        return
    client = Redis.from_url(os.getenv('REDIS_URL', 'redis://127.0.0.1:6379/0'),
                            socket_connect_timeout=2, socket_timeout=2)
    try:
        yield PredictionStorage(client)
    finally:
        await client.aclose()
