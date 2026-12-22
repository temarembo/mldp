import fcntl
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from jobs import moderation_monitor as monitor


@pytest.mark.integration
@pytest.mark.parametrize(("age", "alert"), [(0, False), (599, False), (601, True)])
def test_monitor_metrics(queued_task, run_database, age, alert):
    pending = queued_task()
    recent_failed = queued_task()
    old_failed = queued_task()

    async def operation(pool):
        await pool.execute(
            "UPDATE moderation_results SET created_at=now()-$2*interval '1 second' WHERE id=$1",
            pending.task_id,
            float(age),
        )
        await pool.execute(
            "UPDATE outbox SET published_at=now() WHERE event_id != $1", pending.event.event_id
        )
        await pool.execute(
            "UPDATE outbox SET created_at=now()-interval '12 minutes' WHERE event_id=$1",
            pending.event.event_id,
        )
        for task, minutes in [(recent_failed, 30), (old_failed, 90)]:
            await pool.execute(
                """UPDATE moderation_results SET status='failed',error_message='error',
                   processed_at=now()-$2*interval '1 minute' WHERE id=$1""",
                task.task_id,
                float(minutes),
            )
        record = await monitor.read_metrics(pool)
        assert record["ok"] is True and record["alert"] is alert
        assert record["pending_count"] == 1 and record["outbox_unpublished_count"] == 1
        assert record["failed_last_hour"] == 1
        assert age <= record["pending_oldest_age_seconds"] < age + 5
        assert 720 <= record["outbox_oldest_age_seconds"] < 725

    run_database(operation)


@pytest.mark.integration
def test_empty_monitor_metrics(run_database):
    async def operation(pool):
        record = await monitor.read_metrics(pool)
        assert record == {
            "ok": True,
            "alert": False,
            "pending_count": 0,
            "pending_oldest_age_seconds": 0,
            "outbox_unpublished_count": 0,
            "outbox_oldest_age_seconds": 0,
            "failed_last_hour": 0,
        }

    run_database(operation)


def test_monitor_database_failure_logs_json_without_traceback(monkeypatch, tmp_path, capsys):
    path = tmp_path / "moderation_monitor.log"
    monkeypatch.setenv("MONITOR_LOG_PATH", str(path))
    monkeypatch.setattr(
        monitor, "open_pool", AsyncMock(side_effect=ConnectionRefusedError("DB unavailable"))
    )
    assert monitor.main() == 1
    record = json.loads(path.read_text())
    assert record["ok"] is False and record["error"] == "DB unavailable"
    assert record["time"]
    assert "Traceback" not in capsys.readouterr().err


def test_second_monitor_process_exits_without_work(tmp_path):
    path = tmp_path / "moderation_monitor.log"
    env = os.environ.copy()
    env["MONITOR_LOG_PATH"] = str(path)
    env["DATABASE_URL"] = "postgresql://postgres:postgres@127.0.0.1:1/unreachable"
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = subprocess.run(
            [sys.executable, "-m", "jobs.moderation_monitor"],
            cwd=Path(__file__).resolve().parents[1],
            env=env,
            capture_output=True,
            check=False,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0
        assert result.stderr == "" and not path.exists()
