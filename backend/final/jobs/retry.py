import random
from asyncio import sleep

from observability.metrics import retries

BASE_DELAY = 0.5
MAX_DELAY = 8.0
JITTER = 0.2


class TemporaryModerationError(Exception):
    pass


class PermanentModerationError(Exception):
    pass


class ProcessingFailed(Exception):
    def __init__(self, error: Exception, attempts: int):
        super().__init__(str(error))
        self.error = error
        self.attempts = attempts


def backoff_delay(attempt: int) -> float:
    if attempt < 0:
        raise ValueError("attempt must be nonnegative")
    return min(BASE_DELAY * 2 ** min(attempt, 16), MAX_DELAY) + random.uniform(0, JITTER)


async def handle_with_retry(operation):
    for attempt in range(3):
        try:
            return await operation()
        except PermanentModerationError as exc:
            raise ProcessingFailed(exc, attempt + 1) from exc
        except TemporaryModerationError as exc:
            if attempt == 2:
                raise ProcessingFailed(exc, 3) from exc
            retries.inc()
            await sleep(backoff_delay(attempt))
