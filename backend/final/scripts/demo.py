"""End-to-end check with an independent, non-committing Kafka observer."""

import asyncio
import json
from uuid import uuid4

import httpx
from aiokafka import AIOKafkaConsumer
from prometheus_client.parser import text_string_to_metric_families

from clients.postgres import open_pool
from repositories.items import ItemsRepository
from repositories.users import UsersRepository
from settings import REQUESTS_TOPIC, kafka_servers


def show(step, **values):
    print(json.dumps({"step": step, **values}, ensure_ascii=False), flush=True)


async def seed():
    pool = await open_pool()
    try:
        async with pool.acquire() as conn, conn.transaction():
            seller = await UsersRepository(conn).create(
                first_name="Demo", last_name="Seller", is_verified=False
            )
            return await ItemsRepository(conn).create(
                seller_id=seller,
                name="Велосипед",
                description="Городской",
                category=2,
                images_qty=0,
            )
    finally:
        await pool.close()


async def hits(http):
    metrics = (await http.get("/metrics")).raise_for_status().text
    return next(
        int(sample.value)
        for family in text_string_to_metric_families(metrics)
        for sample in family.samples
        if sample.name == "cache_requests_total" and sample.labels.get("result") == "hit"
    )


async def demo():
    trace = "demo-" + uuid4().hex[:12]
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8000", trust_env=False) as http:
        health = (await http.get("/health/ready")).raise_for_status().json()
        if health["status"] != "ok":
            raise RuntimeError(health)
        item_id = await seed()
        payload = {"item_id": item_id}
        show("ready", **health, **payload)
        async with AIOKafkaConsumer(
            REQUESTS_TOPIC,
            bootstrap_servers=kafka_servers(),
            group_id=None,
            enable_auto_commit=False,
        ) as observer:
            await observer.seek_to_end()
            response = await http.post(
                "/async_predict", json=payload, headers={"X-Request-ID": trace}
            )
            response.raise_for_status()
            assert response.headers["X-Request-ID"] == trace
            task_id = response.json()["task_id"]
            show("accepted", http=response.status_code, trace_id=trace, **response.json())
            async with asyncio.timeout(20):
                async for message in observer:
                    if dict(message.headers).get("trace_id") == trace.encode():
                        event = json.loads(message.value)
                        assert event["task_id"] == task_id and event["item_id"] == item_id
                        show(
                            "kafka",
                            topic=message.topic,
                            partition=message.partition,
                            offset=message.offset,
                            trace_id=trace,
                            **event,
                        )
                        break
        path = f"/moderation_result/{task_id}"
        async with asyncio.timeout(25):
            while True:
                result = (await http.get(path)).raise_for_status()
                if result.json()["status"] != "pending":
                    break
                await asyncio.sleep(0.2)
        assert result.json()["status"] == "completed" and result.json()["is_violation"] is True
        show("result", http=result.status_code, **result.json())
        before = await hits(http)
        repeated = (await http.get(path)).raise_for_status()
        after = await hits(http)
        assert result.json() == repeated.json() and after > before
        show("cache", hits_before=before, hits_after=after, task_id=task_id)
        closed = (await http.post("/close", json=payload)).raise_for_status()
        removed = await http.get(path)
        assert removed.status_code == 404
        show("closed", **closed.json(), result_http=removed.status_code)


if __name__ == "__main__":
    asyncio.run(demo())
