import asyncio
import fcntl
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import asyncpg

from clients.postgres import open_pool
from services.errors import DatabaseUnavailableError
from settings import ROOT


async def read_metrics(pool):
    row = await pool.fetchrow(
        """SELECT
        (SELECT count(*) FROM moderation_results WHERE status='pending') AS pending_count,
        (SELECT coalesce(greatest(0, extract(epoch FROM now()-min(created_at))),0)
           FROM moderation_results WHERE status='pending') AS pending_oldest_age_seconds,
        (SELECT count(*) FROM outbox WHERE published_at IS NULL) AS outbox_unpublished_count,
        (SELECT coalesce(greatest(0, extract(epoch FROM now()-min(created_at))),0)
           FROM outbox WHERE published_at IS NULL) AS outbox_oldest_age_seconds,
        (SELECT count(*) FROM moderation_results WHERE status='failed'
           AND processed_at >= now()-interval '1 hour') AS failed_last_hour"""
    )
    record = dict(row)
    for key in ("pending_oldest_age_seconds", "outbox_oldest_age_seconds"):
        record[key] = float(record[key])
    record.update(ok=True, alert=record["pending_oldest_age_seconds"] > 600)
    return record


async def collect_metrics():
    pool = None
    try:
        pool = await open_pool()
        return await read_metrics(pool)
    except (OSError, asyncpg.PostgresError, DatabaseUnavailableError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        if pool is not None:
            await pool.close()


def main():
    path = Path(os.getenv("MONITOR_LOG_PATH", str(ROOT / "logs/moderation_monitor.log")))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        record = asyncio.run(collect_metrics())
        record["trace_id"] = "-"
        record["time"] = datetime.now(UTC).isoformat()
        with path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")
        return 0 if record["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
