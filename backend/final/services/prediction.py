import asyncio
import hashlib
from asyncio import sleep
from random import random, uniform
from time import perf_counter

from observability.metrics import model_duration, model_predictions
from services.errors import ModelError, ModelTimeoutError
from settings import model_settings


async def evaluate(is_verified_seller: bool, images_qty: int, synchronous=True) -> bool:
    from services.bulkhead import model_slot

    async with model_slot(synchronous):
        return await _evaluate(is_verified_seller, images_qty)


async def _evaluate(is_verified_seller, images_qty):
    cfg = model_settings()
    started = perf_counter()
    result = "error"
    try:
        async with asyncio.timeout(cfg.timeout):
            await sleep(uniform(cfg.delay_min, cfg.delay_max))
            if random() < cfg.failure_rate:
                raise ModelError("Injected model failure")
            allowed = is_verified_seller or images_qty > 0
            result = "ok" if allowed else "violation"
            return allowed
    except TimeoutError as exc:
        result = "timeout"
        raise ModelTimeoutError("Model timed out; use /async_predict or retry later") from exc
    finally:
        model_predictions.labels(result).inc()
        model_duration.observe(perf_counter() - started)


async def predict(ad, repository) -> bool:
    fingerprint = hashlib.sha256(ad.model_dump_json().encode()).hexdigest()

    async def compute(snapshot):
        return await evaluate(ad.is_verified_seller, ad.images_qty)

    return await repository.get_or_compute(ad.item_id, "payload", fingerprint, compute)
