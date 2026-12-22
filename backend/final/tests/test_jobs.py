import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from aiokafka import TopicPartition

from jobs import moderation_worker as worker
from jobs.outbox_relay import relay_once
from jobs.retry import (
    BASE_DELAY,
    JITTER,
    MAX_DELAY,
    PermanentModerationError,
    ProcessingFailed,
    TemporaryModerationError,
    backoff_delay,
    handle_with_retry,
)


@pytest.mark.integration
def test_relay_sends_only_unpublished(queued_task, run_database):
    first, second = queued_task(), queued_task()
    producer = AsyncMock()

    async def operation(pool):
        await pool.execute(
            "UPDATE outbox SET published_at=now() WHERE event_id=$1", first.event.event_id
        )
        assert await relay_once(pool, producer) == 1
        assert await relay_once(pool, producer) == 0
        assert await pool.fetchval("SELECT count(*) FROM outbox WHERE published_at IS NULL") == 0

    run_database(operation)
    producer.send_and_wait.assert_awaited_once()
    assert producer.send_and_wait.await_args.args == ("moderation.requests",)
    assert producer.send_and_wait.await_args.kwargs["key"] == second.message.key
    assert json.loads(producer.send_and_wait.await_args.kwargs["value"]) == second.payload


@pytest.mark.integration
def test_relay_failed_batch_rolls_back_all_marks(queued_task, run_database):
    queued_task()
    queued_task()
    producer = AsyncMock()
    producer.send_and_wait.side_effect = [None, ConnectionError("Kafka unavailable")]

    async def operation(pool):
        with pytest.raises(ConnectionError):
            await relay_once(pool, producer)
        assert (
            await pool.fetchval("SELECT count(*) FROM outbox WHERE published_at IS NOT NULL") == 0
        )
        producer.send_and_wait.side_effect = None
        assert await relay_once(pool, producer) == 2

    run_database(operation)


@pytest.mark.integration
def test_two_relays_skip_locked_rows(queued_task, run_database):
    queued_task()

    async def operation(pool):
        entered, release = asyncio.Event(), asyncio.Event()
        producer = AsyncMock()

        async def send(*args, **kwargs):
            entered.set()
            await release.wait()

        producer.send_and_wait.side_effect = send
        first = asyncio.create_task(relay_once(pool, producer))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            assert await asyncio.wait_for(relay_once(pool, AsyncMock()), 3) == 0
        finally:
            release.set()
            assert await first == 1
        producer.send_and_wait.assert_awaited_once()

    run_database(operation)


@pytest.mark.integration
@pytest.mark.parametrize("concurrent", [False, True])
def test_worker_duplicate_predicts_once(queued_task, run_database, monkeypatch, concurrent):
    task = queued_task(images_qty=0)
    predict = AsyncMock(wraps=worker.simple_predict)
    monkeypatch.setattr(worker, "simple_predict", predict)

    async def operation(pool):
        if concurrent:
            assert sorted(
                await asyncio.gather(
                    worker.process_event(pool, task.event), worker.process_event(pool, task.event)
                )
            ) == [False, True]
        else:
            assert await worker.process_event(pool, task.event) is True
            assert await worker.process_event(pool, task.event) is False
        row = await pool.fetchrow("SELECT * FROM moderation_results WHERE id=$1", task.task_id)
        assert row["status"] == "completed" and row["is_violation"] is True
        assert row["processed_at"] is not None
        assert await pool.fetchval("SELECT count(*) FROM processed_events") == 1

    run_database(operation)
    predict.assert_awaited_once()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("verified", "images", "violation"), [(True, 0, False), (False, 0, True), (False, 1, False)]
)
def test_worker_preserves_prediction_meaning(
    queued_task, run_database, verified, images, violation
):
    task = queued_task(is_verified=verified, images_qty=images)

    async def operation(pool):
        producer, consumer = AsyncMock(), AsyncMock()
        await worker.process_message(pool, producer, consumer, task.message)
        row = await pool.fetchrow("SELECT * FROM moderation_results WHERE id=$1", task.task_id)
        assert row["status"] == "completed" and row["is_violation"] is violation
        producer.send_and_wait.assert_not_awaited()
        consumer.commit.assert_awaited_once_with({TopicPartition(task.message.topic, 1): 8})

    run_database(operation)


@pytest.mark.integration
def test_worker_two_temporary_failures_then_success(queued_task, run_database, monkeypatch):
    task = queued_task(images_qty=1)
    original = worker.simple_predict
    calls = 0

    async def flaky(*args):
        nonlocal calls
        calls += 1
        if calls < 3:
            raise TemporaryModerationError("Model timeout")
        return await original(*args)

    monkeypatch.setattr(worker, "simple_predict", flaky)
    sleep = AsyncMock()
    monkeypatch.setattr("jobs.retry.sleep", sleep)

    async def operation(pool):
        producer, consumer = AsyncMock(), AsyncMock()
        await worker.process_message(pool, producer, consumer, task.message)
        assert (
            await pool.fetchval("SELECT status FROM moderation_results WHERE id=$1", task.task_id)
            == "completed"
        )
        assert await pool.fetchval("SELECT count(*) FROM processed_events") == 1
        producer.send_and_wait.assert_not_awaited()
        consumer.commit.assert_awaited_once()

    run_database(operation)
    assert calls == 3 and sleep.await_count == 2


@pytest.mark.integration
@pytest.mark.parametrize("failure", ["deleted", "exhausted", "invalid"])
def test_worker_failures_go_to_dlq(queued_task, run_database, monkeypatch, failure):
    task = queued_task()
    sleep = AsyncMock()
    monkeypatch.setattr("jobs.retry.sleep", sleep)
    if failure == "exhausted":
        predict = AsyncMock(side_effect=TemporaryModerationError("Model unavailable"))
        monkeypatch.setattr(worker, "simple_predict", predict)
    if failure == "invalid":
        task.message.value = json.dumps({**task.payload, "event_id": "bad-uuid"}).encode()

    async def operation(pool):
        if failure == "deleted":
            await pool.execute("DELETE FROM advertisements WHERE id=$1", task.item_id)
        producer, consumer = AsyncMock(), AsyncMock()
        await worker.process_message(pool, producer, consumer, task.message)
        row = await pool.fetchrow("SELECT * FROM moderation_results WHERE id=$1", task.task_id)
        assert row["status"] == "failed" and row["error_message"]
        assert row["is_violation"] is None and row["processed_at"] is not None
        producer.send_and_wait.assert_awaited_once()
        call = producer.send_and_wait.await_args
        assert call.args == ("moderation.requests.dlq",) and call.kwargs["key"] == task.message.key
        body = json.loads(call.kwargs["value"])
        assert body["original"] == json.loads(task.message.value)
        assert body["attempts"] == (3 if failure == "exhausted" else 1)
        assert body["error_type"] == (
            "TemporaryModerationError" if failure == "exhausted" else "PermanentModerationError"
        )
        assert body["source"] == {"topic": task.message.topic, "partition": 1, "offset": 7}
        assert body["failed_at"]
        consumer.commit.assert_awaited_once()

    run_database(operation)
    assert sleep.await_count == (2 if failure == "exhausted" else 0)


@pytest.mark.integration
def test_dlq_failure_never_commits_or_marks_event(queued_task, run_database, monkeypatch):
    task = queued_task()
    monkeypatch.setattr(
        worker, "simple_predict", AsyncMock(side_effect=PermanentModerationError("Invalid item"))
    )

    async def operation(pool):
        producer, consumer = AsyncMock(), AsyncMock()
        producer.send_and_wait.side_effect = ConnectionError("DLQ unavailable")
        with pytest.raises(ConnectionError):
            await worker.process_message(pool, producer, consumer, task.message)
        consumer.commit.assert_not_awaited()
        assert (
            await pool.fetchval("SELECT status FROM moderation_results WHERE id=$1", task.task_id)
            == "pending"
        )
        assert await pool.fetchval("SELECT count(*) FROM processed_events") == 0

    run_database(operation)


@pytest.mark.integration
def test_commit_failure_can_be_redelivered_without_prediction(
    queued_task, run_database, monkeypatch
):
    task = queued_task()
    predict = AsyncMock(wraps=worker.simple_predict)
    monkeypatch.setattr(worker, "simple_predict", predict)

    async def operation(pool):
        consumer, producer = AsyncMock(), AsyncMock()
        consumer.commit.side_effect = ConnectionError("Lost commit acknowledgement")
        with pytest.raises(ConnectionError):
            await worker.process_message(pool, producer, consumer, task.message)
        consumer.commit.side_effect = None
        await worker.process_message(pool, producer, consumer, task.message)
        assert (
            await pool.fetchval("SELECT status FROM moderation_results WHERE id=$1", task.task_id)
            == "completed"
        )

    run_database(operation)
    predict.assert_awaited_once()


@pytest.mark.parametrize("attempt", [0, 1, 2, 4, 10, 10000])
@pytest.mark.parametrize("fraction", [0.0, 0.5, 1.0])
def test_backoff_bounds(attempt, fraction, monkeypatch):
    monkeypatch.setattr("jobs.retry.random.uniform", lambda low, high: high * fraction)
    expected_base = min(BASE_DELAY * 2 ** min(attempt, 16), MAX_DELAY)
    assert backoff_delay(attempt) == expected_base + JITTER * fraction
    assert backoff_delay(attempt) <= MAX_DELAY + JITTER


def test_backoff_grows_until_cap(monkeypatch):
    monkeypatch.setattr("jobs.retry.random.uniform", lambda low, high: 0)
    values = [backoff_delay(i) for i in range(8)]
    assert values[:5] == [0.5, 1, 2, 4, 8]
    assert values[5:] == [8, 8, 8]


def test_retry_does_not_repeat_permanent_errors(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr("jobs.retry.sleep", sleep)
    operation = AsyncMock(side_effect=PermanentModerationError("Bad input"))
    with pytest.raises(ProcessingFailed) as exc:
        asyncio.run(handle_with_retry(operation))
    assert exc.value.attempts == 1
    operation.assert_awaited_once()
    sleep.assert_not_awaited()


@pytest.mark.integration
@pytest.mark.parametrize("raw", [b"not-json", b"\xff", b"null", b"[]"])
def test_malformed_message_is_dead_lettered_without_poisoning_queue(run_database, raw):
    from types import SimpleNamespace

    message = SimpleNamespace(
        topic="moderation.requests", partition=0, offset=10, key=b"bad", value=raw
    )

    async def operation(pool):
        producer, consumer = AsyncMock(), AsyncMock()
        await worker.process_message(pool, producer, consumer, message)
        body = json.loads(producer.send_and_wait.await_args.kwargs["value"])
        assert body["attempts"] == 1 and body["error_type"] == "PermanentModerationError"
        assert producer.send_and_wait.await_args.kwargs["key"] == b"bad"
        consumer.commit.assert_awaited_once_with({TopicPartition(message.topic, 0): 11})
        assert await pool.fetchval("SELECT count(*) FROM processed_events") == 0

    run_database(operation)


@pytest.mark.integration
def test_failed_result_write_never_commits_offset(queued_task, run_database, monkeypatch):
    task = queued_task()
    monkeypatch.setattr(
        worker, "simple_predict", AsyncMock(side_effect=PermanentModerationError("Invalid item"))
    )
    real_mark_failed = worker.mark_failed
    monkeypatch.setattr(
        worker, "mark_failed", AsyncMock(side_effect=ConnectionError("DB disappeared after DLQ"))
    )

    async def operation(pool):
        producer, consumer = AsyncMock(), AsyncMock()
        with pytest.raises(ConnectionError):
            await worker.process_message(pool, producer, consumer, task.message)
        consumer.commit.assert_not_awaited()
        assert (
            await pool.fetchval("SELECT status FROM moderation_results WHERE id=$1", task.task_id)
            == "pending"
        )
        assert await pool.fetchval("SELECT count(*) FROM processed_events") == 0
        monkeypatch.setattr(worker, "mark_failed", real_mark_failed)
        await worker.process_message(pool, producer, consumer, task.message)
        assert (
            await pool.fetchval("SELECT status FROM moderation_results WHERE id=$1", task.task_id)
            == "failed"
        )
        assert producer.send_and_wait.await_count == 2  # DLQ is also at-least-once.
        consumer.commit.assert_awaited_once()

    run_database(operation)


def test_shutdown_finishes_current_message_before_leaving_group(monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4

    async def scenario():
        entered, finish, stop = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def predict(pool, event):
            entered.set()
            await finish.wait()

        monkeypatch.setattr(worker, "process_event", predict)
        consumer = AsyncMock()
        partition = TopicPartition("moderation.requests", 0)
        record = SimpleNamespace(
            topic=partition.topic,
            partition=0,
            offset=8,
            headers=[],
            value=json.dumps(
                {
                    "event_id": str(uuid4()),
                    "task_id": 1,
                    "item_id": 2,
                    "created_at": "2026-01-01T00:00:00Z",
                }
            ).encode(),
        )
        consumer.getmany.return_value = {partition: [record]}
        task = asyncio.create_task(worker.consume(None, AsyncMock(), consumer, stop))
        await asyncio.wait_for(entered.wait(), 1)
        stop.set()
        consumer.commit.assert_not_awaited()
        finish.set()
        await asyncio.wait_for(task, 1)
        consumer.commit.assert_awaited_once_with({partition: 9})
        consumer.getmany.assert_awaited_once()

    asyncio.run(scenario())


def test_invalid_message_routes_to_dlq_with_trace_before_commit(monkeypatch):
    from types import SimpleNamespace

    producer, consumer = AsyncMock(), AsyncMock()
    mark = AsyncMock()
    monkeypatch.setattr(worker, "mark_failed", mark)
    message = SimpleNamespace(
        topic="moderation.requests",
        partition=1,
        offset=5,
        key=b"7",
        headers=[("trace_id", b"bad-event")],
        value=b"not-json",
    )
    asyncio.run(worker.process_message(None, producer, consumer, message))
    sent = producer.send_and_wait.await_args
    assert sent.args == ("moderation.requests.dlq",)
    assert sent.kwargs["headers"] == message.headers
    assert json.loads(sent.kwargs["value"])["attempts"] == 1
    consumer.commit.assert_awaited_once_with({TopicPartition(message.topic, 1): 6})
