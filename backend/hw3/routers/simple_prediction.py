from fastapi import APIRouter, Depends, HTTPException

from dependencies import get_items_repository, get_prediction_repository
from models.simple_prediction import SimplePredictionRequest
from repositories.items import ItemsRepository
from repositories.prediction import PredictionRepository
from services.simple_prediction import ItemNotFoundError, simple_predict

router = APIRouter()


@router.post("/simple_predict", response_model=bool)
async def simple_predict_endpoint(
    ad: SimplePredictionRequest,
    items_repository: ItemsRepository = Depends(get_items_repository),
    prediction_repository: PredictionRepository = Depends(get_prediction_repository),
) -> bool:
    try:
        return await simple_predict(ad.item_id, items_repository, prediction_repository)
    except ItemNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Item not found") from exc
