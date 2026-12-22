import asyncio
import base64
import json
import logging
import os
import signal
from datetime import UTC, datetime
from weakref import WeakValueDictionary

import asyncpg
from aiokafka import TopicPartition
from aiokafka.errors import CommitFailedError
from prometheus_client import start_http_server
from pydantic import ValidationError
from redis.exceptions import RedisError

from clients.kafka import create_consumer, create_producer
from clients.postgres import open_pool
from clients.redis import cache_context
from jobs.retry import (
    PermanentModerationError,
    ProcessingFailed,
    TemporaryModerationError,
    handle_with_retry,
)
from models.moderation import ModerationEvent
from observability.metrics import dlq, messages, task_e2e
from observability.tracing import configure_logging, trace_id, valid_trace
from repositories.common import connection, invalidate_cache, lock_item
from repositories.items import ItemsRepository
from repositories.prediction import PredictionRepository
from services.errors import (
    ConcurrentUpdateError,
    DatabaseUnavailableError,
    ItemClosedError,
    ModelError,
    ModelTimeoutError,
)
from services.simple_prediction import ItemNotFoundError, simple_predict
from settings import DLQ_TOPIC

_event_locks = WeakValueDictionary()

logger = logging.getLogger(__name__)


def parse_event(value: bytes) -> ModerationEvent:
    try:
        return ModerationEvent.model_validate_json(value)
    except (ValidationError, ValueError, TypeError) as exc:
        raise PermanentModerationError("Invalid moderation message") from exc


async def process_event(pool, event: ModerationEvent) -> bool:
    # Coalesce simultaneous redeliveries in this worker without borrowing a DB
    # connection. Cross-process finalization is still deduplicated in PostgreSQL.
    lock = _event_locks.setdefault(event.event_id, asyncio.Lock())
    async with lock:
        return await _process_event(pool, event)


async def _process_event(pool, event):
    try:
        async with cache_context(pool=pool) as cache:
            async with connection(pool) as conn, conn.transaction():
                await lock_item(conn, event.item_id)
                duplicate = await conn.fetchval(
                    "SELECT 1 FROM processed_events WHERE event_id=$1", event.event_id
                )
                if duplicate:
                    messages.labels("duplicate").inc()
                    return False
                task = await conn.fetchrow(
                    "SELECT item_id,status,created_at FROM moderation_results WHERE id=$1",
                    event.task_id,
                )
                if task is None:
                    raise PermanentModerationError("Task not found")
                if task["item_id"] != event.item_id:
                    raise PermanentModerationError("Event item does not match task")
                if task["status"] != "pending":
                    messages.labels("duplicate").inc()
                    return False
            allowed = await simple_predict(
                event.item_id, ItemsRepository(pool), PredictionRepository(pool, cache), False
            )
            async with connection(pool) as conn, conn.transaction():
                await lock_item(conn, event.item_id)
                task = await conn.fetchrow(
                    "SELECT item_id,status,created_at FROM moderation_results WHERE id=$1 FOR UPDATE",
                    event.task_id,
                )
                if task is None:
                    raise PermanentModerationError(
                        "Task was deleted or item closed during prediction"
                    )
                inserted = await conn.fetchval(
                    "INSERT INTO processed_events(event_id) VALUES($1) ON CONFLICT DO NOTHING RETURNING event_id",
                    event.event_id,
                )
                if inserted is None or task["status"] != "pending":
                    messages.labels("duplicate").inc()
                    return False
                await conn.execute(
                    """UPDATE moderation_results SET status='completed',is_violation=$2,
                       processed_at=now(),error_message=NULL WHERE id=$1""",
                    event.task_id,
                    not allowed,
                )
                await invalidate_cache(conn, cache, event.item_id)
            logger.info(
                "moderation.completed",
                extra={
                    "task_id": event.task_id,
                    "item_id": event.item_id,
                    "event_id": str(event.event_id),
                },
            )
            messages.labels("completed").inc()
            task_e2e.observe(max(0, (datetime.now(UTC) - task["created_at"]).total_seconds()))
            return True
    except (ItemNotFoundError, ItemClosedError) as exc:
        raise PermanentModerationError("Item was deleted or closed before moderation") from exc
    except (
        ModelError,
        ModelTimeoutError,
        DatabaseUnavailableError,
        ConcurrentUpdateError,
        asyncpg.PostgresError,
        OSError,
        TimeoutError,
        RedisError,
    ) as exc:
        raise TemporaryModerationError(str(exc)) from exc
    except (TemporaryModerationError, PermanentModerationError):
        raise
    except Exception as exc:
        raise PermanentModerationError(
            f"Unexpected moderation error: {type(exc).__name__}"
        ) from exc


async def mark_failed(pool, event, task_id, error):
    row = None
    async with cache_context(pool=pool) as cache, connection(pool) as conn, conn.transaction():
        if task_id is not None:
            item_id = await conn.fetchval(
                "SELECT item_id FROM moderation_results WHERE id=$1", task_id
            )
            if item_id is not None:
                await lock_item(conn, item_id)
                row = await conn.fetchrow(
                    """UPDATE moderation_results SET status='failed',is_violation=NULL,error_message=$2,
                       processed_at=now() WHERE id=$1 AND status='pending' RETURNING created_at""",
                    task_id,
                    str(error)[:2000],
                )
                await invalidate_cache(conn, cache, item_id)
        if event is not None:
            await conn.execute(
                "INSERT INTO processed_events(event_id) VALUES($1) ON CONFLICT DO NOTHING",
                event.event_id,
            )
    if row is not None:
        task_e2e.observe(max(0, (datetime.now(UTC) - row["created_at"]).total_seconds()))


def original_payload(message):
    try:
        return json.loads(message.value)
    except (ValueError, TypeError, UnicodeError):
        return {"raw_base64": base64.b64encode(message.value or b"").decode()}


async def process_message(pool, producer, consumer, message):
    headers = dict(getattr(message, "headers", None) or [])
    request_id = valid_trace((headers.get("trace_id") or b"").decode("utf-8", errors="replace"))
    token = trace_id.set(request_id)
    try:
        logger.info("moderation.received")
        return await _process_message(pool, producer, consumer, message)
    finally:
        trace_id.reset(token)


async def _process_message(pool, producer, consumer, message):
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
    body = {
        "original": original,
        "error_type": type(failure.error).__name__,
        "error": str(failure.error),
        "attempts": failure.attempts,
        "failed_at": datetime.now(UTC).isoformat(),
        "source": {
            "topic": message.topic,
            "partition": message.partition,
            "offset": message.offset,
        },
    }
    # A failed DLQ write must leave the offset uncommitted and the task retryable.
    await asyncio.wait_for(
        producer.send_and_wait(
            DLQ_TOPIC,
            key=message.key,
            value=json.dumps(body).encode(),
            headers=[("trace_id", trace_id.get().encode())],
        ),
        timeout=10,
    )
    dlq.inc()
    task_id = event.task_id if event is not None else None
    if task_id is None and isinstance(original, dict):
        candidate = original.get("task_id")
        if type(candidate) is int and 0 < candidate <= 2_147_483_647:
            task_id = candidate
    await mark_failed(pool, event, task_id, failure.error)
    messages.labels("failed").inc()


async def consume(pool, producer, consumer, stopping):
    # A bounded poll lets an idle process exit too. Auto-commit is disabled:
    # any record fetched during shutdown stays available for redelivery.
    while not stopping.is_set():
        batches = await consumer.getmany(timeout_ms=300, max_records=1)
        for batch in batches.values():
            for message in batch:
                while not stopping.is_set():
                    try:
                        await process_message(pool, producer, consumer, message)
                        break
                    except CommitFailedError:
                        raise
                    except Exception:
                        logger.exception("Message remains uncommitted; retrying the same offset")
                        await pause_before_retry(stopping)


async def pause_before_retry(stopping):
    try:
        await asyncio.wait_for(stopping.wait(), timeout=2)
    except TimeoutError:
        pass


async def main():
    from contextlib import AsyncExitStack

    start_http_server(int(os.getenv("WORKER_METRICS_PORT", "8001")), addr="0.0.0.0")
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stopping.set)
    while not stopping.is_set():
        try:
            async with AsyncExitStack() as stack:
                pool = await open_pool()
                stack.push_async_callback(pool.close)
                producer = create_producer()
                stack.push_async_callback(producer.stop)
                await producer.start()
                consumer = create_consumer()
                stack.push_async_callback(consumer.stop)
                await consumer.start()
                await consume(pool, producer, consumer, stopping)
        except Exception:
            logger.exception("Worker connection failed; reconnecting")
            await pause_before_retry(stopping)
    logger.info("worker.stopped")


if __name__ == "__main__":
    configure_logging()
    asyncio.run(main())
