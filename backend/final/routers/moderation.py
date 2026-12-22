from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request

from models.moderation import ModerationResult, TaskCreated
from models.simple_prediction import SimplePredictionRequest
from repositories.moderation import ModerationRepository
from services.simple_prediction import ItemNotFoundError

router = APIRouter()


def get_moderation_repository(request: Request):
    return ModerationRepository(request.app.state.db_pool, request.app.state.cache)


def validated_task_id(task_id: Annotated[str, Path(pattern=r"^[1-9][0-9]{0,9}$")]) -> int:
    value = int(task_id)
    if value > 2_147_483_647:
        raise HTTPException(status_code=400, detail="task_id exceeds PostgreSQL INTEGER range")
    return value


@router.post("/async_predict", response_model=TaskCreated, status_code=202)
async def async_predict(
    ad: SimplePredictionRequest,
    repository: Annotated[ModerationRepository, Depends(get_moderation_repository)],
):
    try:
        return await repository.create_task(ad.item_id)
    except ItemNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Item not found") from exc


@router.get("/moderation_result/{task_id}", response_model=ModerationResult)
async def moderation_result(
    task_id: Annotated[int, Depends(validated_task_id)],
    repository: Annotated[ModerationRepository, Depends(get_moderation_repository)],
):
    result = await repository.get_result(task_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return result
