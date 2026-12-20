import asyncio
import json
import logging

from aiokafka import AIOKafkaProducer

from database import open_pool
from settings import kafka_servers
from observability.tracing import trace_id,configure_logging
from repositories.common import connection
from observability.metrics import outbox_unpublished, outbox_oldest
from prometheus_client import start_http_server
import os

logger = logging.getLogger(__name__)


async def relay_once(pool, producer, batch_size=20):
    await update_outbox_metrics(pool)
    async with connection(pool) as conn:
        async with conn.transaction():
            rows = await conn.fetch(
                """SELECT event_id, topic, key, payload, trace_id FROM outbox
                   WHERE published_at IS NULL ORDER BY created_at, event_id
                   LIMIT $1 FOR UPDATE SKIP LOCKED""", batch_size,
            )
            for row in rows:
                payload = row["payload"]
                if not isinstance(payload, str):
                    payload = json.dumps(payload)
                await asyncio.wait_for(
                    producer.send_and_wait(row["topic"], key=row["key"].encode(), value=payload.encode(),headers=[("trace_id",row["trace_id"].encode())]),
                    timeout=10,
                )
                logger.info('outbox.published',extra=dict(trace_id=row['trace_id'],event_id=str(row['event_id']),item_id=int(row['key'])))
                await conn.execute("UPDATE outbox SET published_at=now() WHERE event_id=$1", row["event_id"])
            return len(rows)


async def update_outbox_metrics(pool):
    async with connection(pool) as conn:
        row = await conn.fetchrow(
            """SELECT count(*) AS total,COALESCE(GREATEST(0,EXTRACT(EPOCH FROM now()-min(created_at))),0)::float8 AS age
               FROM outbox WHERE published_at IS NULL""",
        )
    outbox_unpublished.set(row['total'])
    outbox_oldest.set(row['age'])


async def main():
    start_http_server(int(os.getenv('RELAY_METRICS_PORT','8002')), addr='0.0.0.0')
    while True:
        pool = producer = monitor = None
        try:
            pool = await open_pool()
            producer = AIOKafkaProducer(bootstrap_servers=kafka_servers(), enable_idempotence=True,
                                       request_timeout_ms=5000)
            async def monitor_queue():
                while True:
                    try:
                        await update_outbox_metrics(pool)
                    except Exception:
                        outbox_unpublished.set(float('nan'))
                        outbox_oldest.set(float('nan'))
                        logger.warning('Cannot refresh outbox metrics')
                    await asyncio.sleep(1)
            monitor = asyncio.create_task(monitor_queue())
            await producer.start()
            while True:
                try:
                    if not await relay_once(pool, producer):
                        await asyncio.sleep(1)
                except Exception:
                    logger.exception("Relay attempt failed; rows remain unpublished")
                    await asyncio.sleep(2)
        except Exception:
            logger.exception("Relay connection failed; reconnecting")
            await asyncio.sleep(2)
        finally:
            if monitor is not None:
                monitor.cancel()
                await asyncio.gather(monitor,return_exceptions=True)
            if producer is not None:
                await producer.stop()
            if pool is not None:
                await pool.close()


if __name__ == "__main__":
    configure_logging()
    asyncio.run(main())
