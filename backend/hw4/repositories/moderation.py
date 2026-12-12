import json
from uuid import uuid4

from services.simple_prediction import ItemNotFoundError
from settings import REQUESTS_TOPIC


class ModerationRepository:
    def __init__(self, pool):
        self.pool = pool

    async def create_task(self, item_id: int) -> dict:
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                exists = await conn.fetchval("SELECT id FROM items WHERE id=$1 FOR KEY SHARE", item_id)
                if exists is None:
                    raise ItemNotFoundError(item_id)
                row = await conn.fetchrow(
                    "INSERT INTO moderation_results (item_id) VALUES ($1) RETURNING id, created_at", item_id,
                )
                event_id = uuid4()
                payload = dict(event_id=str(event_id), task_id=row["id"], item_id=item_id,
                               created_at=row["created_at"].isoformat())
                await conn.execute(
                    "INSERT INTO outbox (event_id, topic, key, payload) VALUES ($1,$2,$3,$4::jsonb)",
                    event_id, REQUESTS_TOPIC, str(item_id), json.dumps(payload),
                )
                return dict(task_id=row["id"], status="pending")

    async def get_result(self, task_id: int):
        row = await self.pool.fetchrow(
            "SELECT id AS task_id, status, is_violation, error_message FROM moderation_results WHERE id=$1", task_id,
        )
        return dict(row) if row is not None else None
