import asyncio
from unittest.mock import AsyncMock

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from clients.redis import cache_context
from jobs.moderation_worker import process_event
from jobs.retry import PermanentModerationError
from repositories.items import ItemsRepository
from repositories.moderation import ModerationRepository
from repositories.prediction import PredictionRepository
from repositories.users import UsersRepository
from services.simple_prediction import simple_predict

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("images", [0, 1])
def test_repeated_api_prediction_uses_cache_then_database_without_model(
    client, create_item, run_database, model_sleep, images
):
    item_id = create_item(images_qty=images)
    expected = images > 0
    assert client.post("/simple_predict", json={"item_id": item_id}).json() is expected
    assert client.post("/simple_predict", json={"item_id": item_id}).json() is expected
    assert model_sleep.await_count == 1

    async def evict(pool):
        async with cache_context() as cache:
            await cache.delete(f"prediction:item:{item_id}")

    run_database(evict)
    assert client.post("/simple_predict", json={"item_id": item_id}).json() is expected
    assert model_sleep.await_count == 1  # Cache miss reads the saved PostgreSQL result.


def test_payload_changes_recompute_and_cannot_poison_item_decision(
    client, create_item, valid_payload, model_sleep
):
    item_id = create_item(images_qty=0)
    valid_payload.update(item_id=item_id, images_qty=1)
    assert client.post("/predict", json=valid_payload).json() is True
    assert client.post("/predict", json=valid_payload).json() is True
    assert client.post("/simple_predict", json={"item_id": item_id}).json() is False
    valid_payload["images_qty"] = 0
    assert client.post("/predict", json=valid_payload).json() is False
    assert model_sleep.await_count == 3


def test_pending_cache_is_invalidated_by_worker(client, queued_task, run_database):
    task = queued_task(images_qty=0)
    url = f"/moderation_result/{task.task_id}"
    assert client.get(url).json()["status"] == "pending"
    run_database(lambda pool: process_event(pool, task.event))
    response = client.get(url)
    assert response.status_code == 200
    assert response.json()["status"] == "completed"
    assert response.json()["is_violation"] is True


def test_failed_task_invalidates_pending_cache(client, queued_task, run_database):
    from jobs.moderation_worker import mark_failed

    task = queued_task()
    url = f"/moderation_result/{task.task_id}"
    assert client.get(url).json()["status"] == "pending"
    run_database(
        lambda pool: mark_failed(pool, task.event, task.task_id, RuntimeError("model failed"))
    )
    assert client.get(url).json()["status"] == "failed"


def test_close_removes_decisions_tasks_cache_and_prevents_late_worker(
    client, queued_task, run_database, valid_payload
):
    task = queued_task(images_qty=1)
    item_id = task.item_id
    valid_payload["item_id"] = item_id
    assert client.post("/predict", json=valid_payload).status_code == 200
    assert client.post("/simple_predict", json={"item_id": item_id}).json() is True
    run_database(lambda pool: process_event(pool, task.event))
    assert client.get(f"/moderation_result/{task.task_id}").json()["status"] == "completed"

    # Queue another request; its already delivered message may arrive after close.
    async def queue(pool):
        import json

        from models.moderation import ModerationEvent

        await ModerationRepository(pool).create_task(item_id)
        raw = await pool.fetchval(
            "SELECT payload FROM outbox WHERE key=$1 ORDER BY created_at DESC LIMIT 1", str(item_id)
        )
        return ModerationEvent.model_validate(json.loads(raw))

    late_event = run_database(queue)
    response = client.post("/close", json={"item_id": item_id})
    assert response.status_code == 200
    assert response.json() == {"item_id": item_id, "is_closed": True}
    assert client.post("/close", json={"item_id": item_id}).status_code == 200
    assert client.get(f"/moderation_result/{task.task_id}").status_code == 404
    for endpoint, payload in [
        ("/predict", valid_payload),
        ("/simple_predict", {"item_id": item_id}),
        ("/async_predict", {"item_id": item_id}),
    ]:
        assert client.post(endpoint, json=payload).status_code == 409

    async def check(pool):
        assert (
            await pool.fetchval("SELECT is_closed FROM advertisements WHERE id=$1", item_id) is True
        )
        assert await pool.fetchval("SELECT count(*) FROM prediction_results") == 0
        assert await pool.fetchval("SELECT count(*) FROM moderation_results") == 0
        assert await pool.fetchval("SELECT count(*) FROM outbox WHERE published_at IS NULL") == 0
        with pytest.raises(PermanentModerationError):
            await process_event(pool, late_event)
        assert await pool.fetchval("SELECT count(*) FROM prediction_results") == 0
        async with cache_context() as cache:
            for key in [
                f"prediction:item:{item_id}",
                f"prediction:payload:{item_id}",
                f"task:{task.task_id}",
            ]:
                assert await cache.get(key) is None

    run_database(check)


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"item_id": 0},
        {"item_id": -1},
        {"item_id": 2147483648},
        {"item_id": True},
        {"item_id": "1"},
        {"item_id": 1.0},
        {"item_id": None},
        {"item_id": 1, "extra": 0},
        [],
        None,
    ],
)
def test_close_rejects_invalid_input(client, payload):
    assert client.post("/close", json=payload).status_code == 400


def test_close_missing_and_malformed(client):
    assert client.post("/close", json={"item_id": 1}).status_code == 404
    assert client.post("/close").status_code == 400
    assert (
        client.post("/close", content="{", headers={"Content-Type": "application/json"}).status_code
        == 400
    )


@pytest.mark.parametrize("mutation", ["item", "seller"])
def test_data_changes_invalidate_item_payload_and_task_results(
    client, queued_task, run_database, valid_payload, mutation
):
    task = queued_task(images_qty=0)
    item_id = task.item_id
    valid_payload.update(item_id=item_id, images_qty=0)
    assert client.post("/simple_predict", json={"item_id": item_id}).json() is False
    assert client.post("/predict", json=valid_payload).json() is False
    assert client.get(f"/moderation_result/{task.task_id}").json()["status"] == "pending"

    async def update(pool):
        if mutation == "item":
            await ItemsRepository(pool).update(
                item_id, name="Updated", description="B", category=1, images_qty=1
            )
        else:
            seller_id = await pool.fetchval(
                "SELECT seller_id FROM advertisements WHERE id=$1", item_id
            )
            assert await UsersRepository(pool).set_verified(seller_id, True)
        assert await pool.fetchval("SELECT count(*) FROM prediction_results") == 0
        assert await pool.fetchval("SELECT count(*) FROM moderation_results") == 0
        async with cache_context() as cache:
            assert await cache.get(f"prediction:payload:{item_id}") is None

    run_database(update)
    assert client.get(f"/moderation_result/{task.task_id}").status_code == 404
    assert client.post("/simple_predict", json={"item_id": item_id}).json() is True


def test_redis_invalidation_failure_commits_close_and_rejects_stale_cache(
    client, create_item, run_database
):
    item_id = create_item(images_qty=1)
    assert client.post("/simple_predict", json={"item_id": item_id}).json() is True

    async def check(pool):
        cache = AsyncMock()
        cache.invalidate.side_effect = RedisConnectionError("offline")
        await ItemsRepository(pool, cache).close(item_id)
        assert (
            await pool.fetchval("SELECT is_closed FROM advertisements WHERE id=$1", item_id) is True
        )
        assert await pool.fetchval("SELECT count(*) FROM prediction_results") == 0
        async with cache_context() as real:
            # The old bytes physically survived; the API must reject them via DB fence.
            assert await real.client.get(real.key(f"prediction:item:{item_id}")) is not None

    run_database(check)
    assert client.post("/simple_predict", json={"item_id": item_id}).status_code == 409


@pytest.mark.parametrize("worker", [False, True])
def test_close_finishes_while_model_waits_and_prevents_late_result(
    create_item, queued_task, run_database, monkeypatch, worker
):
    task = queued_task() if worker else None
    item_id = task.item_id if worker else create_item()

    async def check(pool):
        entered, release = asyncio.Event(), asyncio.Event()

        async def evaluate(*args, **kwargs):
            entered.set()
            await release.wait()
            return True

        monkeypatch.setattr("services.simple_prediction.evaluate", evaluate)
        async with cache_context() as cache:
            repo = PredictionRepository(pool, cache)
            operation = (
                process_event(pool, task.event)
                if worker
                else simple_predict(item_id, ItemsRepository(pool), repo)
            )
            prediction = asyncio.create_task(operation)
            await asyncio.wait_for(entered.wait(), 3)
            from services.errors import ItemClosedError

            try:
                await asyncio.wait_for(ItemsRepository(pool, cache).close(item_id), 1)
            finally:
                release.set()
            with pytest.raises(PermanentModerationError if worker else ItemClosedError):
                await prediction
            assert await pool.fetchval("SELECT count(*) FROM prediction_results") == 0
            assert await pool.fetchval("SELECT count(*) FROM moderation_results") == 0
            assert await cache.get(f"prediction:item:{item_id}") is None

    run_database(check)


def test_close_rejects_fill_delayed_until_after_commit(create_item, run_database, monkeypatch):
    item_id = create_item()

    async def check(pool):
        async with cache_context() as cache:
            entered, release = asyncio.Event(), asyncio.Event()
            real_set = cache.set

            async def delayed_set(*args, **kwargs):
                entered.set()
                await release.wait()
                assert await real_set(*args, **kwargs) is False

            monkeypatch.setattr(cache, "set", delayed_set)
            repo = PredictionRepository(pool, cache)
            prediction = asyncio.create_task(simple_predict(item_id, ItemsRepository(pool), repo))
            await asyncio.wait_for(entered.wait(), 3)
            await ItemsRepository(pool, cache).close(item_id)
            release.set()
            assert await prediction is False
            assert await cache.get(f"prediction:item:{item_id}") is None
            assert await pool.fetchval("SELECT count(*) FROM prediction_results") == 0

    run_database(check)


def test_close_reports_unavailable_database_as_503(client, create_item):
    from dependencies import get_items_repository
    from main import app

    item_id = create_item()
    items = AsyncMock()
    from services.errors import DatabaseUnavailableError

    items.close.side_effect = DatabaseUnavailableError("Database unavailable; retry later")
    app.dependency_overrides[get_items_repository] = lambda: items
    try:
        response = client.post("/close", json={"item_id": item_id})
        assert response.status_code == 503
        assert response.json() == {"detail": "Database unavailable; retry later"}
    finally:
        app.dependency_overrides.pop(get_items_repository, None)
