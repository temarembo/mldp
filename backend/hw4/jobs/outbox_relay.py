import asyncio
import json
import logging

from aiokafka import AIOKafkaProducer

from database import open_pool
from settings import kafka_servers

logger = logging.getLogger(__name__)


async def relay_once(pool, producer, batch_size=20):
    async with pool.acquire() as conn:
        async with conn.transaction():
            rows = await conn.fetch(
                """SELECT event_id, topic, key, payload FROM outbox
                   WHERE published_at IS NULL ORDER BY created_at, event_id
                   LIMIT $1 FOR UPDATE SKIP LOCKED""", batch_size,
            )
            for row in rows:
                payload = row["payload"]
                if not isinstance(payload, str):
                    payload = json.dumps(payload)
                await asyncio.wait_for(
                    producer.send_and_wait(row["topic"], key=row["key"].encode(), value=payload.encode()),
                    timeout=10,
                )
                await conn.execute("UPDATE outbox SET published_at=now() WHERE event_id=$1", row["event_id"])
            return len(rows)


async def main():
    while True:
        pool = producer = None
        try:
            pool = await open_pool()
            producer = AIOKafkaProducer(bootstrap_servers=kafka_servers(), enable_idempotence=True,
                                       request_timeout_ms=5000)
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
            if producer is not None:
                await producer.stop()
            if pool is not None:
                await pool.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
