from uuid import uuid4

import pytest

from jobs.cleanup import LOCK, prune


@pytest.mark.integration
def test_retention_and_competing_cleanup(run_database):
    async def scenario(pool):
        old, fresh, pending = uuid4(), uuid4(), uuid4()
        await pool.executemany(
            """
            INSERT INTO outbox(event_id, topic, key, payload, created_at, published_at)
            VALUES($1,'topic','1','{}',now()-interval '30 days',now()-make_interval(days => $2))
        """,
            [(old, 15), (fresh, 1), (pending, None)],
        )
        await pool.execute(
            """
            INSERT INTO processed_events(event_id,processed_at)
            VALUES($1,now()-interval '20 days'), ($2,now())
        """,
            old,
            fresh,
        )
        async with pool.acquire() as other, other.transaction():
            await other.execute("SELECT pg_advisory_xact_lock($1,$2)", *LOCK)
            assert await prune(pool, 14) is None
            assert await other.fetchval("SELECT count(*) FROM outbox") == 3
        assert await prune(pool, 14) == {"outbox": 1, "processed_events": 1}
        assert {r[0] for r in await pool.fetch("SELECT event_id FROM outbox")} == {fresh, pending}
        assert await pool.fetchval("SELECT event_id FROM processed_events") == fresh
        assert await prune(pool, 14) == {"outbox": 0, "processed_events": 0}

    run_database(scenario)
