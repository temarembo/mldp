from repositories.items import ItemsRepository
from repositories.prediction import PredictionRepository
from services.prediction import predict


class ItemNotFoundError(Exception):
    pass


async def simple_predict(
    item_id: int,
    items_repository: ItemsRepository,
    prediction_repository: PredictionRepository,
) -> bool:
    ad = await items_repository.get_for_prediction(item_id)
    if ad is None:
        raise ItemNotFoundError(item_id)
    return predict(
        item_id=ad.item_id,
        is_verified_seller=ad.is_verified_seller,
        images_qty=ad.images_qty,
        repository=prediction_repository,
    )
