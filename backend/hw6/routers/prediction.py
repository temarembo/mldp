from fastapi import APIRouter, BackgroundTasks, Depends

from dependencies import get_prediction_repository
from models.prediction import PredictionRequest
from repositories.prediction import PredictionRepository
from services.prediction import predict
from services.audit import write_prediction_audit

router = APIRouter()


@router.post("/predict", response_model=bool)
async def predict_endpoint(
    background_tasks: BackgroundTasks,
    ad: PredictionRequest,
    repository: PredictionRepository = Depends(get_prediction_repository),
) -> bool:
    result = await predict(ad, repository)
    background_tasks.add_task(write_prediction_audit, ad.item_id, result, "/predict")
    return result
