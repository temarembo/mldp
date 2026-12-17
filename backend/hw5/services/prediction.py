import hashlib
from asyncio import sleep
from random import uniform


async def evaluate(is_verified_seller: bool, images_qty: int) -> bool:
    # Async sleep yields the event loop; only a genuinely new evaluation waits.
    await sleep(uniform(0.1, 6.0))
    return is_verified_seller or images_qty > 0


async def predict(ad, repository) -> bool:
    fingerprint = hashlib.sha256(ad.model_dump_json().encode()).hexdigest()
    async def compute(conn):
        return await evaluate(ad.is_verified_seller, ad.images_qty)
    return await repository.get_or_compute(ad.item_id, 'payload', fingerprint, compute)
