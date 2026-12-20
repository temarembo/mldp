from fastapi import Request

from repositories.items import ItemsRepository
from repositories.prediction import PredictionRepository
from repositories.users import UsersRepository


def get_prediction_repository(request: Request) -> PredictionRepository:
    return PredictionRepository(request.app.state.db_pool, request.app.state.cache)


def get_items_repository(request: Request) -> ItemsRepository:
    return ItemsRepository(request.app.state.db_pool, request.app.state.cache)


def get_users_repository(request: Request) -> UsersRepository:
    return UsersRepository(request.app.state.db_pool, request.app.state.cache)
