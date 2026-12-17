from repositories.items import ItemsRepository
from services.errors import ItemNotFoundError
from services.prediction import evaluate


async def simple_predict(item_id, items_repository, prediction_repository) -> bool:
    async def compute(conn):
        # Use the repository's locked connection, including in the worker.
        ad = await items_repository.get_for_prediction(item_id, connection=conn)
        if ad is None:
            raise ItemNotFoundError(item_id)
        return await evaluate(ad.is_verified_seller, ad.images_qty)
    return await prediction_repository.get_or_compute(item_id, 'item', 'item-v1', compute)
