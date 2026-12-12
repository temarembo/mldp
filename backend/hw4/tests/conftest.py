import asyncio
from contextlib import closing
import os
from pathlib import Path
import subprocess
import sys

import asyncpg
import psycopg2
import pytest
from fastapi.testclient import TestClient

from dependencies import get_prediction_repository
from main import app
from repositories.items import ItemsRepository
from repositories.prediction import PredictionRepository
from repositories.users import UsersRepository

ROOT = Path(__file__).resolve().parents[1]
# A fixed separate local database: tests never truncate the application database hw.
TEST_DATABASE_URL = "postgresql://postgres:postgres@127.0.0.1:5436/hw4_test"
TEST_CONNECTION = dict(host="127.0.0.1", port=5436, user="postgres",
                       password="postgres", connect_timeout=5)


@pytest.fixture(scope="session")
def database():
    conn = psycopg2.connect(dbname="hw4", **TEST_CONNECTION)
    try:
        conn.autocommit = True
        with conn.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_database WHERE datname = %s", ("hw4_test",))
            if cursor.fetchone() is None:
                cursor.execute("CREATE DATABASE hw4_test")
    finally:
        conn.close()

    env = os.environ.copy()
    env.update(PGHOST="127.0.0.1", PGPORT="5436", PGUSER="postgres",
               PGPASSWORD="postgres", PGDATABASE="hw4_test")
    result = subprocess.run(
        [str(Path(sys.executable).parent / "pgmigrate"), "-d", str(ROOT / "db"),
         "-c", "", "-t", "latest", "migrate"],
        env=env, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return TEST_DATABASE_URL


@pytest.fixture
def clean_database(database):
    def clean():
        with closing(psycopg2.connect(dbname="hw4_test", **TEST_CONNECTION)) as conn:
            with conn.cursor() as cursor:
                cursor.execute("TRUNCATE TABLE processed_events, outbox, moderation_results, items, users RESTART IDENTITY")
            conn.commit()
    clean()
    try:
        yield database
    finally:
        clean()


@pytest.fixture
def run_database(clean_database):
    def run(operation):
        async def wrapped():
            async with asyncpg.create_pool(clean_database, min_size=1, max_size=2) as pool:
                return await operation(pool)
        return asyncio.run(wrapped())
    return run


@pytest.fixture
def create_item(run_database):
    def create(*, is_verified=False, images_qty=0, violations_qty=0):
        async def operation(pool):
            seller_id = await UsersRepository(pool).create(
                first_name="Иван", last_name="Иванов", is_verified=is_verified,
                violations_qty=violations_qty,
            )
            return await ItemsRepository(pool).create(
                seller_id=seller_id, name="Велосипед", description="Почти новый",
                category=2, images_qty=images_qty,
            )
        return run_database(operation)
    return create


@pytest.fixture
def repository():
    return PredictionRepository()


@pytest.fixture
def client(repository, clean_database, monkeypatch, tmp_path):
    monkeypatch.setenv("AUDIT_LOG_PATH", str(tmp_path / "predictions.jsonl"))
    monkeypatch.setenv("DATABASE_URL", clean_database)
    app.dependency_overrides[get_prediction_repository] = lambda: repository
    try:
        with TestClient(app, raise_server_exceptions=False) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_prediction_repository, None)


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
            message = SimpleNamespace(topic="moderation.requests", partition=1, offset=7,
                                      key=str(item_id).encode(), value=json.dumps(payload).encode())
            return SimpleNamespace(task_id=task["task_id"], item_id=item_id, payload=payload,
                                   event=ModerationEvent.model_validate(payload), message=message)
        return run_database(operation)
    return create
