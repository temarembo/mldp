import asyncio
import os
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import psycopg2
import pytest
from fastapi.testclient import TestClient

from clients.redis import cache_context
from main import app
from repositories.items import ItemsRepository
from repositories.users import UsersRepository

ROOT = Path(__file__).resolve().parents[1]
# A fixed separate local database: tests never truncate the application database hw.
TEST_DATABASE_URL = "postgresql://postgres:postgres@127.0.0.1:5439/final_test"
TEST_CONNECTION = {
    "host": "127.0.0.1",
    "port": 5439,
    "user": "postgres",
    "password": "postgres",
    "connect_timeout": 5,
}


@pytest.fixture(scope="session")
def database():
    conn = psycopg2.connect(dbname="final", **TEST_CONNECTION)
    try:
        conn.autocommit = True
        with conn.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_database WHERE datname = %s", ("final_test",))
            if cursor.fetchone() is None:
                cursor.execute("CREATE DATABASE final_test")
    finally:
        conn.close()

    env = os.environ.copy()
    env.update(
        PGHOST="127.0.0.1",
        PGPORT="5439",
        PGUSER="postgres",
        PGPASSWORD="postgres",
        PGDATABASE="final_test",
    )
    result = subprocess.run(
        [
            str(Path(sys.executable).parent / "pgmigrate"),
            "-d",
            str(ROOT / "db"),
            "-c",
            "",
            "-t",
            "latest",
            "migrate",
        ],
        env=env,
        capture_output=True,
        check=False,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return TEST_DATABASE_URL


@pytest.fixture
def clean_database(database):
    def clean():
        with closing(psycopg2.connect(dbname="final_test", **TEST_CONNECTION)) as conn:
            with conn.cursor() as cursor:
                cursor.execute(
                    "TRUNCATE TABLE processed_events, outbox, moderation_results, prediction_results, item_versions, advertisements, users RESTART IDENTITY"
                )
            conn.commit()

    clean()
    try:
        yield database
    finally:
        clean()


@pytest.fixture
def run_database(clean_database):
    with asyncio.Runner() as runner:

        def run(operation):
            async def wrapped():
                async with asyncpg.create_pool(
                    clean_database, min_size=1, max_size=5, command_timeout=20
                ) as pool:
                    return await operation(pool)

            return runner.run(wrapped())

        yield run


@pytest.fixture
def create_item(run_database):
    def create(*, is_verified=False, images_qty=0, violations_qty=0):
        async def operation(pool):
            seller_id = await UsersRepository(pool).create(
                first_name="Иван",
                last_name="Иванов",
                is_verified=is_verified,
                violations_qty=violations_qty,
            )
            return await ItemsRepository(pool).create(
                seller_id=seller_id,
                name="Велосипед",
                description="Почти новый",
                category=2,
                images_qty=images_qty,
            )

        return run_database(operation)

    return create


@pytest.fixture
def repository(run_database):
    # Synchronous test facade; production clients own connections on their loop.
    class SavedResults:
        def get(self, item_id):
            async def read(pool):
                return await pool.fetchval(
                    "SELECT is_allowed FROM prediction_results WHERE item_id=$1 ORDER BY source LIMIT 1",
                    item_id,
                )

            return run_database(read)

    return SavedResults()


@pytest.fixture
def client(clean_database, monkeypatch, tmp_path):
    monkeypatch.setenv("AUDIT_LOG_PATH", str(tmp_path / "predictions.jsonl"))
    monkeypatch.setenv("DATABASE_URL", clean_database)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def model_sleep(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr("services.prediction.sleep", sleep)
    return sleep


@pytest.fixture(autouse=True)
def redis_namespace(monkeypatch, request):
    prefix = "test:final:" + uuid4().hex
    monkeypatch.setenv("REDIS_PREFIX", prefix)
    yield prefix
    if request.node.get_closest_marker("integration"):

        async def cleanup():
            async with cache_context() as cache:
                keys = [key async for key in cache.client.scan_iter(match=prefix + ":*")]
                if keys:
                    await cache.client.delete(*keys)

        asyncio.run(cleanup())


@pytest.fixture
def valid_payload():
    return {
        "seller_id": 1,
        "is_verified_seller": False,
        "item_id": 10,
        "name": "Велосипед",
        "description": "Почти новый",
        "category": 2,
        "images_qty": 1,
    }


@pytest.fixture
def queued_task(create_item, run_database):
    import json
    from types import SimpleNamespace

    from models.moderation import ModerationEvent
    from repositories.moderation import ModerationRepository

    def create(**kwargs):
        item_id = create_item(**kwargs)

        async def operation(pool):
            task = await ModerationRepository(pool).create_task(item_id)
            row = await pool.fetchrow("SELECT * FROM outbox WHERE key=$1", str(item_id))
            payload = json.loads(row["payload"])
            message = SimpleNamespace(
                topic="moderation.requests",
                partition=1,
                offset=7,
                key=str(item_id).encode(),
                value=json.dumps(payload).encode(),
            )
            return SimpleNamespace(
                task_id=task["task_id"],
                item_id=item_id,
                payload=payload,
                event=ModerationEvent.model_validate(payload),
                message=message,
            )

        return run_database(operation)

    return create
