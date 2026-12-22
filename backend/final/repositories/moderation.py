import json
import logging
from uuid import uuid4

from clients.redis import PENDING_TTL, RESULT_TTL, cache_context
from observability.tracing import trace_id
from repositories.common import connection, lock_item, require_open
from settings import REQUESTS_TOPIC


class ModerationRepository:
    def __init__(self, pool, cache=None):
        self.pool = pool
        self.cache = cache

    async def create_task(self, item_id: int) -> dict:
        async with connection(self.pool) as conn, conn.transaction():
            await lock_item(conn, item_id)
            await require_open(conn, item_id)
            row = await conn.fetchrow(
                "INSERT INTO moderation_results (item_id) VALUES ($1) RETURNING id, created_at",
                item_id,
            )
            event_id = uuid4()
            payload = {
                "event_id": str(event_id),
                "task_id": row["id"],
                "item_id": item_id,
                "created_at": row["created_at"].isoformat(),
            }
            await conn.execute(
                "INSERT INTO outbox (event_id, topic, key, payload,trace_id) VALUES ($1,$2,$3,$4::jsonb,$5)",
                event_id,
                REQUESTS_TOPIC,
                str(item_id),
                json.dumps(payload),
                trace_id.get(),
            )
            logging.getLogger("api").info(
                "moderation.task.created",
                extra={"task_id": row["id"], "item_id": item_id, "event_id": str(event_id)},
            )
            return {"task_id": row["id"], "status": "pending"}

    async def get_result(self, task_id: int):
        key = f"task:{task_id}"
        async with cache_context(self.cache, pool=self.pool) as cache:
            cached = await cache.get(key)
            if cached is not None:
                return cached
            async with connection(self.pool) as conn, conn.transaction():
                item_id = await conn.fetchval(
                    "SELECT item_id FROM moderation_results WHERE id=$1", task_id
                )
                if item_id is None:
                    return None
                await lock_item(conn, item_id)
                # Re-read after the lock: close/update may have deleted the task.
                row = await conn.fetchrow(
                    "SELECT id AS task_id, status, is_violation, error_message FROM moderation_results WHERE id=$1",
                    task_id,
                )
                if row is None:
                    return None
                generation = str(
                    await conn.fetchval(
                        "SELECT cache_generation FROM item_versions WHERE item_id=$1", item_id
                    )
                    or 0
                )
                result = dict(row)
            ttl = PENDING_TTL if result["status"] == "pending" else RESULT_TTL
            await cache.set(key, item_id=item_id, generation=generation, value=result, ttl=ttl)
            return result
