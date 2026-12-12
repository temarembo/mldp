from fastapi import Request

from repositories.items import ItemsRepository
from repositories.prediction import PredictionRepository
from repositories.users import UsersRepository

_repository = PredictionRepository()


def get_prediction_repository() -> PredictionRepository:
    return _repository


def get_items_repository(request: Request) -> ItemsRepository:
    return ItemsRepository(request.app.state.db_pool)


def get_users_repository(request: Request) -> UsersRepository:
    return UsersRepository(request.app.state.db_pool)
