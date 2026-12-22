import json
from datetime import datetime
from unittest.mock import AsyncMock

import asyncpg
import pytest

from repositories.moderation import ModerationRepository


@pytest.mark.integration
def test_async_predict_creates_task_and_outbox_without_prediction(
    client, create_item, run_database, monkeypatch
):
    prediction = AsyncMock(side_effect=AssertionError("Must run in worker"))
    monkeypatch.setattr("jobs.moderation_worker.simple_predict", prediction)
    item_id = create_item()
    response = client.post("/async_predict", json={"item_id": item_id})
    assert response.status_code == 202
    task_id = response.json()["task_id"]
    assert response.json() == {"task_id": task_id, "status": "pending"}
    prediction.assert_not_awaited()

    async def verify(pool):
        task = await pool.fetchrow("SELECT * FROM moderation_results WHERE id=$1", task_id)
        assert task["item_id"] == item_id and task["status"] == "pending"
        assert task["is_violation"] is None and task["processed_at"] is None
        row = await pool.fetchrow("SELECT * FROM outbox")
        payload = json.loads(row["payload"])
        assert row["topic"] == "moderation.requests" and row["key"] == str(item_id)
        assert row["published_at"] is None
        assert payload == {
            "event_id": str(row["event_id"]),
            "task_id": task_id,
            "item_id": item_id,
            "created_at": task["created_at"].isoformat(),
        }

    run_database(verify)


@pytest.mark.integration
def test_async_predict_unknown_item_creates_nothing(client, run_database):
    assert client.post("/async_predict", json={"item_id": 1}).status_code == 404

    async def verify(pool):
        assert await pool.fetchval("SELECT count(*) FROM moderation_results") == 0
        assert await pool.fetchval("SELECT count(*) FROM outbox") == 0

    run_database(verify)


@pytest.mark.integration
@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"item_id": 0},
        {"item_id": -1},
        {"item_id": 2147483648},
        {"item_id": "1"},
        {"item_id": True},
        {"item_id": 1.0},
        {"item_id": None},
        {"item_id": 1, "extra": 1},
    ],
)
def test_async_predict_invalid_input(client, payload):
    assert client.post("/async_predict", json=payload).status_code == 400


@pytest.mark.integration
@pytest.mark.parametrize("status", ["pending", "completed", "failed"])
def test_result_statuses(client, queued_task, run_database, status):
    task = queued_task()
    violation = True if status == "completed" else None
    error = "model failed" if status == "failed" else None

    async def setup(pool):
        await pool.execute(
            """UPDATE moderation_results SET status=$2, is_violation=$3, error_message=$4,
               processed_at=CASE WHEN $2='pending' THEN NULL ELSE now() END WHERE id=$1""",
            task.task_id,
            status,
            violation,
            error,
        )

    run_database(setup)
    response = client.get(f"/moderation_result/{task.task_id}")
    assert response.status_code == 200
    assert response.json() == {
        "task_id": task.task_id,
        "status": status,
        "is_violation": violation,
        "error_message": error,
    }


@pytest.mark.integration
def test_result_unknown_task(client):
    assert client.get("/moderation_result/1").status_code == 404


@pytest.mark.integration
@pytest.mark.parametrize(
    "task_id", ["0", "-1", "2147483648", "999999999999999", "abc", "1.0", "true"]
)
def test_result_invalid_id(client, task_id):
    assert client.get(f"/moderation_result/{task_id}").status_code == 400


@pytest.mark.integration
def test_outbox_failure_rolls_back_task(create_item, run_database):
    item_id = create_item()

    async def operation(pool):
        await pool.execute(
            "ALTER TABLE outbox ADD CONSTRAINT test_reject_outbox CHECK (false) NOT VALID"
        )
        try:
            with pytest.raises(asyncpg.CheckViolationError):
                await ModerationRepository(pool).create_task(item_id)
            assert await pool.fetchval("SELECT count(*) FROM moderation_results") == 0
            assert await pool.fetchval("SELECT count(*) FROM outbox") == 0
        finally:
            await pool.execute("ALTER TABLE outbox DROP CONSTRAINT test_reject_outbox")

    run_database(operation)


@pytest.mark.integration
@pytest.mark.parametrize("endpoint", ["/predict", "/simple_predict"])
@pytest.mark.parametrize("images_qty", [0, 1])
def test_successful_prediction_is_audited(
    client, create_item, valid_payload, tmp_path, endpoint, images_qty
):
    expected = images_qty > 0
    item_id = create_item(images_qty=images_qty)
    valid_payload["item_id"] = item_id
    valid_payload["images_qty"] = images_qty
    payload = {"item_id": item_id} if endpoint == "/simple_predict" else valid_payload
    response = client.post(endpoint, json=payload)
    assert response.status_code == 200 and response.json() is expected
    records = [
        json.loads(line) for line in (tmp_path / "predictions.jsonl").read_text().splitlines()
    ]
    assert len(records) == 1
    assert records[0]["item_id"] == item_id and records[0]["result"] is expected
    assert records[0]["endpoint"] == endpoint
    assert records[0]["trace_id"] == response.headers["X-Request-ID"]
    assert datetime.fromisoformat(records[0]["time"]).tzinfo is not None


@pytest.mark.integration
def test_audit_failure_does_not_change_response(client, create_item, tmp_path, monkeypatch):
    monkeypatch.setenv(
        "AUDIT_LOG_PATH", str(tmp_path)
    )  # A directory cannot be opened as an append file.
    item_id = create_item(images_qty=1)
    response = client.post("/simple_predict", json={"item_id": item_id})
    assert response.status_code == 200 and response.json() is True
