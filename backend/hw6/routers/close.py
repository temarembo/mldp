from fastapi import APIRouter, Depends
from pydantic import BaseModel
from dependencies import get_items_repository
from models.simple_prediction import SimplePredictionRequest

router = APIRouter()


class CloseResponse(BaseModel):
    item_id: int
    is_closed: bool


@router.post('/close', response_model=CloseResponse)
async def close(ad: SimplePredictionRequest, repository=Depends(get_items_repository)):
    return await repository.close(ad.item_id)
