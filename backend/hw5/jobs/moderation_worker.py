import asyncio
import base64
import json
import logging
from datetime import datetime, timezone

import asyncpg
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition
from pydantic import ValidationError
from aiokafka.errors import CommitFailedError

from database import open_pool
from jobs.retry import (PermanentModerationError, ProcessingFailed,
                        TemporaryModerationError, backoff_delay, handle_with_retry)
from models.moderation import ModerationEvent
from repositories.items import ItemsRepository
from repositories.prediction import PredictionRepository
from services.simple_prediction import ItemNotFoundError, simple_predict
from services.errors import ItemClosedError
from repositories.common import lock_item
from storage.redis import cache_context
from redis.exceptions import RedisError
from settings import DLQ_TOPIC, REQUESTS_TOPIC, kafka_servers

logger = logging.getLogger(__name__)


def parse_event(value: bytes) -> ModerationEvent:
    try:
        return ModerationEvent.model_validate_json(value)
    except (ValidationError, ValueError, TypeError) as exc:
        raise PermanentModerationError("Invalid moderation message") from exc


async def process_event(pool, event: ModerationEvent) -> bool:
    try:
        async with cache_context() as cache, pool.acquire() as conn:
            async with conn.transaction():
                await lock_item(conn, event.item_id)
                inserted = await conn.fetchval(
                    """INSERT INTO processed_events (event_id) VALUES ($1)
                       ON CONFLICT DO NOTHING RETURNING event_id""", event.event_id,
                )
                if inserted is None:
                    logger.info("Skipping duplicate event %s", event.event_id)
                    return False
                task = await conn.fetchrow(
                    "SELECT item_id, status FROM moderation_results WHERE id=$1 FOR UPDATE", event.task_id,
                )
                if task is None:
                    raise PermanentModerationError("Task not found")
                if task["item_id"] != event.item_id:
                    raise PermanentModerationError("Event item does not match task")
                if task["status"] != "pending":
                    logger.info("Task %s is already finalized", event.task_id)
                    return False
                allowed = await simple_predict(event.item_id, ItemsRepository(conn), PredictionRepository(conn, cache))
                await conn.execute(
                    """UPDATE moderation_results SET status='completed', is_violation=$2,
                       processed_at=now(), error_message=NULL WHERE id=$1""",
                    event.task_id, not allowed,
                )
                await cache.invalidate(event.item_id)
                return True
    except (ItemNotFoundError, ItemClosedError) as exc:
        raise PermanentModerationError("Item was deleted or closed before moderation") from exc
    except (asyncpg.PostgresError, OSError, TimeoutError, RedisError) as exc:
        raise TemporaryModerationError(str(exc)) from exc
    except (TemporaryModerationError, PermanentModerationError):
        raise
    except Exception as exc:
        raise PermanentModerationError(f"Unexpected moderation error: {type(exc).__name__}") from exc


async def mark_failed(pool, event, task_id, error):
    async with cache_context() as cache, pool.acquire() as conn:
        async with conn.transaction():
            if task_id is not None:
                item_id = await conn.fetchval('SELECT item_id FROM moderation_results WHERE id=$1', task_id)
                if item_id is not None:
                    await lock_item(conn, item_id)
                    await cache.invalidate(item_id)
                await conn.execute(
                    """UPDATE moderation_results SET status='failed', is_violation=NULL,
                       error_message=$2, processed_at=now() WHERE id=$1 AND status='pending'""",
                    task_id, str(error)[:2000],
                )
            if event is not None:
                await conn.execute(
                    "INSERT INTO processed_events (event_id) VALUES ($1) ON CONFLICT DO NOTHING", event.event_id,
                )


def original_payload(message):
    try:
        return json.loads(message.value)
    except (ValueError, TypeError, UnicodeError):
        return {"raw_base64": base64.b64encode(message.value or b"").decode()}


async def process_message(pool, producer, consumer, message):
    event = None
    try:
        event = parse_event(message.value)
        await handle_with_retry(lambda: process_event(pool, event))
    except (PermanentModerationError, ProcessingFailed) as exc:
        failure = exc if isinstance(exc, ProcessingFailed) else ProcessingFailed(exc, 1)
        await send_failure(pool, producer, message, event, failure)
    await consumer.commit({TopicPartition(message.topic, message.partition): message.offset + 1})


async def send_failure(pool, producer, message, event, failure):
    original = original_payload(message)
    body = dict(original=original, error_type=type(failure.error).__name__,
                error=str(failure.error), attempts=failure.attempts,
                failed_at=datetime.now(timezone.utc).isoformat(),
                source=dict(topic=message.topic, partition=message.partition, offset=message.offset))
    # A failed DLQ write must leave the offset uncommitted and the task retryable.
    await asyncio.wait_for(
        producer.send_and_wait(DLQ_TOPIC, key=message.key, value=json.dumps(body).encode()), timeout=10,
    )
    task_id = event.task_id if event is not None else None
    if task_id is None and isinstance(original, dict):
        candidate = original.get("task_id")
        if type(candidate) is int and 0 < candidate <= 2_147_483_647:
            task_id = candidate
    await mark_failed(pool, event, task_id, failure.error)


async def main():
    while True:
        pool = producer = consumer = None
        try:
            pool = await open_pool()
            producer = AIOKafkaProducer(bootstrap_servers=kafka_servers(), enable_idempotence=True,
                                       request_timeout_ms=5000)
            consumer = AIOKafkaConsumer(
                REQUESTS_TOPIC, bootstrap_servers=kafka_servers(), group_id="moderation-worker",
                enable_auto_commit=False, auto_offset_reset="earliest", max_poll_interval_ms=300000,
            )
            await producer.start()
            await consumer.start()
            async for message in consumer:
                # Never advance to a later offset while this message is not durable.
                while True:
                    try:
                        await process_message(pool, producer, consumer, message)
                        break
                    except CommitFailedError:
                        raise  # Rejoin the group after a rebalance; durable results are deduplicated.
                    except Exception:
                        logger.exception("Message remains uncommitted; retrying the same offset")
                        await asyncio.sleep(2)
        except Exception:
            logger.exception("Worker connection failed; reconnecting")
            await asyncio.sleep(2)
        finally:
            if consumer is not None:
                await consumer.stop()
            if producer is not None:
                await producer.stop()
            if pool is not None:
                await pool.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
