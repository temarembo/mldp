import asyncio
import os
from contextlib import asynccontextmanager
from weakref import WeakKeyDictionary

from observability.metrics import model_in_flight, model_rejected
from services.errors import ModelRejectedError

_semaphores = WeakKeyDictionary()


@asynccontextmanager
async def model_slot(enabled=True):
    limit = int(os.getenv("MODEL_MAX_CONCURRENCY", "32"))
    queue_timeout = float(os.getenv("MODEL_QUEUE_TIMEOUT_S", ".05"))
    if limit < 0 or queue_timeout <= 0:
        raise ValueError("Model concurrency must be nonnegative and queue timeout positive")
    semaphore = None
    if enabled and limit:
        loop = asyncio.get_running_loop()
        state = _semaphores.get(loop)
        if state is None or state[0] != limit:
            state = (limit, asyncio.Semaphore(limit))
            _semaphores[loop] = state
        semaphore = state[1]
        try:
            async with asyncio.timeout(queue_timeout):
                await semaphore.acquire()
        except TimeoutError as exc:
            model_rejected.inc()
            raise ModelRejectedError("Model is overloaded; retry later") from exc
    if enabled:
        model_in_flight.inc()
    try:
        yield
    finally:
        if enabled:
            model_in_flight.dec()
        if semaphore is not None:
            semaphore.release()
