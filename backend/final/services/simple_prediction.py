from services.errors import ItemNotFoundError
from services.prediction import evaluate


async def simple_predict(
    item_id, items_repository, prediction_repository, synchronous=True
) -> bool:
    async def compute(snapshot):
        if snapshot is None:
            raise ItemNotFoundError(item_id)
        return await evaluate(snapshot.is_verified_seller, snapshot.images_qty, synchronous)

    async def load(conn):
        return await items_repository.get_for_prediction(item_id, connection=conn)

    return await prediction_repository.get_or_compute(item_id, "item", "item-v1", compute, load)
