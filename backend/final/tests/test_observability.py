import asyncio
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from observability.middleware import MetricsMiddleware
from routers.health import router as health_router


def value(name, labels=None):
    return REGISTRY.get_sample_value(name, labels or {}) or 0


@pytest.fixture
def metrics_client():
    app = FastAPI()
    app.add_middleware(MetricsMiddleware)
    app.include_router(health_router)

    @app.get("/moderation_result/{task_id}")
    async def task(task_id: int):
        return {"task_id": task_id}

    @app.get("/broken")
    async def broken():
        raise RuntimeError("failure")

    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def test_route_template_unknown_paths_and_500(metrics_client):
    labels = {"method": "GET", "path": "/moderation_result/{task_id}", "status": "200"}
    before = value("http_requests_total", labels)
    for i in [1, 2]:
        assert metrics_client.get(f"/moderation_result/{i}").status_code == 200
    assert value("http_requests_total", labels) - before == 2
    assert (
        REGISTRY.get_sample_value(
            "http_requests_total",
            {"method": "GET", "path": "/moderation_result/1", "status": "200"},
        )
        is None
    )
    missing = {"method": "GET", "path": "unmatched", "status": "404"}
    before = value("http_requests_total", missing)
    assert metrics_client.get("/missing/123").status_code == 404
    assert value("http_requests_total", missing) - before == 1
    errors = {"method": "GET", "path": "/broken", "status": "500"}
    before = value("http_requests_total", errors)
    in_flight = value("http_in_flight_requests")
    assert metrics_client.get("/broken").status_code == 500
    assert value("http_requests_total", errors) - before == 1
    assert value("http_in_flight_requests") == in_flight


@pytest.mark.parametrize(
    ("db_ok", "redis_ok", "code", "status"),
    [
        (True, True, 200, "ok"),
        (True, False, 200, "degraded"),
        (False, True, 503, "unavailable"),
        (False, False, 503, "unavailable"),
    ],
)
def test_health_checks_and_exclusion(metrics_client, db_ok, redis_ok, code, status):
    conn, pool, cache = AsyncMock(), AsyncMock(), AsyncMock()
    pool.acquire.return_value = conn
    if not db_ok:
        pool.acquire.side_effect = ConnectionError("private database details")
    if not redis_ok:
        cache.client.ping.side_effect = ConnectionError("private Redis details")
    metrics_client.app.state.db_pool = pool
    metrics_client.app.state.cache = cache
    assert metrics_client.get("/health/live").status_code == 200
    pool.acquire.assert_not_awaited()
    cache.client.ping.assert_not_awaited()
    response = metrics_client.get("/health/ready")
    assert response.status_code == code and response.json()["status"] == status
    assert response.json()["dependencies"] == {
        "postgres": "ok" if db_ok else "unavailable",
        "redis": "ok" if redis_ok else "unavailable",
    }
    assert metrics_client.get("/metrics").status_code == 200
    for path in ["/metrics", "/health/live", "/health/ready"]:
        assert (
            REGISTRY.get_sample_value(
                "http_request_duration_seconds_count", {"method": "GET", "path": path}
            )
            is None
        )


def test_model_timeout_returns_503_and_counts_timeout(monkeypatch, model_sleep):
    from dependencies import get_items_repository, get_prediction_repository
    from main import app
    from models.prediction import PredictionRequest

    monkeypatch.setenv("MODEL_DELAY_MIN_S", ".03")
    monkeypatch.setenv("MODEL_DELAY_MAX_S", ".03")
    monkeypatch.setenv("MODEL_TIMEOUT_S", ".001")
    monkeypatch.setattr("services.prediction.sleep", asyncio.sleep)
    repo = AsyncMock()

    async def compute(item_id, source, fingerprint, callback, load=None):
        return await callback(
            PredictionRequest(
                item_id=item_id,
                seller_id=1,
                is_verified_seller=False,
                name="A",
                description="",
                category=1,
                images_qty=1,
            )
        )

    repo.get_or_compute.side_effect = compute
    # ASGITransport bypasses lifespan, so this is a real route without a real DB.
    import httpx

    app.dependency_overrides[get_prediction_repository] = lambda: repo
    app.dependency_overrides[get_items_repository] = lambda: AsyncMock()
    before = value("model_predictions_total", {"result": "timeout"})
    try:

        async def run():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                return await client.post("/simple_predict", json={"item_id": 1})

        response = asyncio.run(run())
        assert response.status_code == 503
        assert "/async_predict" in response.json()["detail"]
        assert value("model_predictions_total", {"result": "timeout"}) - before == 1
    finally:
        app.dependency_overrides.clear()


def test_retries_and_dlq_metrics_only_count_actual_actions(monkeypatch):
    from types import SimpleNamespace

    from jobs import moderation_worker as worker
    from jobs.retry import ProcessingFailed, TemporaryModerationError, handle_with_retry

    operation = AsyncMock(side_effect=TemporaryModerationError("slow"))
    monkeypatch.setattr("jobs.retry.sleep", AsyncMock())
    retry_before = value("moderation_retries_total")
    with pytest.raises(ProcessingFailed):
        asyncio.run(handle_with_retry(operation))
    assert value("moderation_retries_total") - retry_before == 2
    monkeypatch.setattr(worker, "mark_failed", AsyncMock())
    message = SimpleNamespace(
        value=b"{}", key=b"k", topic="moderation.requests", partition=0, offset=0
    )
    failure = ProcessingFailed(TemporaryModerationError("slow"), 3)
    producer = AsyncMock()
    before = value("moderation_dlq_total")
    asyncio.run(worker.send_failure(None, producer, message, None, failure))
    assert value("moderation_dlq_total") - before == 1
    producer.send_and_wait.side_effect = ConnectionError("broker unavailable")
    with pytest.raises(ConnectionError):
        asyncio.run(worker.send_failure(None, producer, message, None, failure))
    assert value("moderation_dlq_total") - before == 1


@pytest.mark.integration
def test_real_api_degrades_on_redis_connection_error(client, create_item, monkeypatch):
    from redis.asyncio import Redis
    from redis.exceptions import ConnectionError

    item_id = create_item(images_qty=1)
    monkeypatch.setattr(Redis, "eval", AsyncMock(side_effect=ConnectionError("offline")))
    before = value("cache_requests_total", {"result": "error"})
    response = client.post("/simple_predict", json={"item_id": item_id})
    assert response.status_code == 200 and response.json() is True
    assert value("cache_requests_total", {"result": "error"}) > before


def test_bulkhead_rejects_with_retry_after_and_releases_capacity(monkeypatch):
    import httpx

    from dependencies import get_items_repository, get_prediction_repository
    from main import app
    from models.prediction import PredictionRequest

    monkeypatch.setenv("MODEL_MAX_CONCURRENCY", "1")
    monkeypatch.setenv("MODEL_QUEUE_TIMEOUT_S", ".01")
    monkeypatch.setenv("MODEL_TIMEOUT_S", "2")
    repo = AsyncMock()

    async def compute(item_id, source, fingerprint, callback, load=None):
        return await callback(
            PredictionRequest(
                item_id=item_id,
                seller_id=1,
                is_verified_seller=False,
                name="A",
                description="",
                category=1,
                images_qty=1,
            )
        )

    repo.get_or_compute.side_effect = compute
    app.dependency_overrides[get_prediction_repository] = lambda: repo
    app.dependency_overrides[get_items_repository] = lambda: AsyncMock()

    async def run():
        entered, release = asyncio.Event(), asyncio.Event()

        async def hold(delay):
            entered.set()
            await release.wait()

        monkeypatch.setattr("services.prediction.sleep", hold)
        inflight = value("model_in_flight")
        rejected = value("model_rejected_total")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            first = asyncio.create_task(client.post("/simple_predict", json={"item_id": 1}))
            await asyncio.wait_for(entered.wait(), 1)
            assert value("model_in_flight") == inflight + 1
            try:
                second = await client.post("/simple_predict", json={"item_id": 2})
                assert second.status_code == 503 and second.headers["Retry-After"] == "1"
                assert value("model_rejected_total") - rejected == 1
            finally:
                release.set()
            assert (await first).status_code == 200
        assert value("model_in_flight") == inflight

    try:
        asyncio.run(run())
    finally:
        app.dependency_overrides.clear()


def test_trace_header_is_returned_and_context_is_reset():
    from observability.tracing import TraceMiddleware, trace_id

    app = FastAPI()
    app.add_middleware(TraceMiddleware)

    @app.get("/trace")
    async def echo():
        return {"trace_id": trace_id.get()}

    with TestClient(app) as client:
        response = client.get("/trace", headers={"X-Request-ID": "final-test-123"})
        assert response.headers["X-Request-ID"] == "final-test-123"
        assert response.json()["trace_id"] == "final-test-123"
        other = client.get("/trace")
        assert len(other.headers["X-Request-ID"]) == 32
        assert other.headers["X-Request-ID"] != "final-test-123"
    assert trace_id.get() == "-"


def test_metric_labels_never_contain_identifiers():
    for metric in REGISTRY.collect():
        for sample in metric.samples:
            assert not (
                {"item_id", "task_id", "seller_id", "trace_id", "request_id"} & sample.labels.keys()
            )


@pytest.mark.integration
def test_trace_crosses_outbox_kafka_headers_and_worker_context(
    client, create_item, run_database, monkeypatch
):
    from types import SimpleNamespace

    from jobs import moderation_worker as worker
    from jobs.outbox_relay import relay_once
    from observability.tracing import trace_id

    request_id = "final-trace-integration"
    item_id = create_item(images_qty=1)
    response = client.post(
        "/async_predict", json={"item_id": item_id}, headers={"X-Request-ID": request_id}
    )
    assert response.status_code == 202 and response.headers["X-Request-ID"] == request_id

    async def run(pool):
        row = await pool.fetchrow("SELECT * FROM outbox")
        assert row["trace_id"] == request_id
        producer, consumer = AsyncMock(), AsyncMock()
        await relay_once(pool, producer)
        call = producer.send_and_wait.await_args
        assert call.kwargs["headers"] == [("trace_id", request_id.encode())]
        message = SimpleNamespace(
            value=call.kwargs["value"],
            key=call.kwargs["key"],
            headers=call.kwargs["headers"],
            topic="moderation.requests",
            partition=0,
            offset=0,
        )
        original = worker.process_event

        async def traced(*args):
            assert trace_id.get() == request_id
            return await original(*args)

        monkeypatch.setattr(worker, "process_event", traced)
        await worker.process_message(pool, producer, consumer, message)
        assert trace_id.get() == "-"
        assert (
            await pool.fetchval(
                "SELECT status FROM moderation_results WHERE id=$1", response.json()["task_id"]
            )
            == "completed"
        )

    run_database(run)


@pytest.mark.integration
@pytest.mark.parametrize("failure", ["timeout", "error"])
def test_worker_real_model_failures_retry_and_reach_dlq(
    queued_task, run_database, monkeypatch, failure
):
    from jobs import moderation_worker as worker

    task = queued_task()
    monkeypatch.setattr("jobs.retry.sleep", AsyncMock())
    if failure == "timeout":
        monkeypatch.setenv("MODEL_DELAY_MIN_S", ".03")
        monkeypatch.setenv("MODEL_DELAY_MAX_S", ".03")
        monkeypatch.setenv("MODEL_TIMEOUT_S", ".001")
        monkeypatch.setattr("services.prediction.sleep", asyncio.sleep)
    else:
        monkeypatch.setenv("MODEL_FAILURE_RATE", "1")
    before = value("model_predictions_total", {"result": failure})
    retried = value("moderation_retries_total")
    dead = value("moderation_dlq_total")

    async def run(pool):
        producer, consumer = AsyncMock(), AsyncMock()
        await worker.process_message(pool, producer, consumer, task.message)
        assert (
            await pool.fetchval("SELECT status FROM moderation_results WHERE id=$1", task.task_id)
            == "failed"
        )

    run_database(run)
    assert value("model_predictions_total", {"result": failure}) - before == 3
    assert value("moderation_retries_total") - retried == 2
    assert value("moderation_dlq_total") - dead == 1


def test_pool_acquisition_timeout_returns_503_without_model(monkeypatch, model_sleep):
    import httpx

    from dependencies import get_items_repository, get_prediction_repository
    from main import app
    from repositories.prediction import PredictionRepository

    pool, cache = AsyncMock(), AsyncMock()
    pool.acquire.side_effect = TimeoutError("pool exhausted")
    cache.get.return_value = None
    repo = PredictionRepository(pool, cache)
    app.dependency_overrides[get_prediction_repository] = lambda: repo
    app.dependency_overrides[get_items_repository] = lambda: AsyncMock()

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            return await client.post("/simple_predict", json={"item_id": 1})

    try:
        response = asyncio.run(run())
        assert response.status_code == 503
        assert response.json() == {"detail": "Database pool unavailable; retry later"}
        model_sleep.assert_not_awaited()
        pool.acquire.assert_awaited_once_with(timeout=0.2)
    finally:
        app.dependency_overrides.clear()


def test_http_measurement_ends_before_background_task_finishes():
    from types import SimpleNamespace

    async def run():
        background_started, release = asyncio.Event(), asyncio.Event()

        async def handler(scope, receive, send):
            scope["route"] = SimpleNamespace(path="/background")
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})
            background_started.set()
            await release.wait()

        before = value("http_in_flight_requests")
        labels = {"method": "GET", "path": "/background", "status": "200"}
        count = value("http_requests_total", labels)
        request = asyncio.create_task(
            MetricsMiddleware(handler)(
                {"type": "http", "path": "/background", "method": "GET"}, AsyncMock(), AsyncMock()
            )
        )
        await background_started.wait()
        try:
            assert value("http_in_flight_requests") == before
            assert value("http_requests_total", labels) - count == 1
        finally:
            release.set()
        await request
        assert value("http_requests_total", labels) - count == 1

    asyncio.run(run())
