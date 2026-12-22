import asyncio
from unittest.mock import AsyncMock

import pytest

from dependencies import get_items_repository
from main import app
from models.prediction import PredictionRequest
from repositories.items import ItemsRepository
from services.simple_prediction import ItemNotFoundError, simple_predict


@pytest.mark.integration
@pytest.mark.parametrize(
    ("is_verified", "images_qty", "expected"),
    [(True, 0, True), (True, 2, True), (False, 0, False), (False, 2, True)],
)
def test_simple_predict_decision(
    client, create_item, repository, is_verified, images_qty, expected
):
    item_id = create_item(is_verified=is_verified, images_qty=images_qty, violations_qty=5)
    response = client.post("/simple_predict", json={"item_id": item_id})
    assert response.status_code == 200
    assert response.json() is expected
    assert repository.get(item_id) is expected


@pytest.mark.integration
@pytest.mark.parametrize("item_id", [1, 2_147_483_647])
def test_simple_predict_missing_item(client, repository, item_id):
    response = client.post("/simple_predict", json={"item_id": item_id})
    assert response.status_code == 404
    assert response.json() == {"detail": "Item not found"}
    assert repository.get(item_id) is None


@pytest.mark.integration
@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"item_id": 0},
        {"item_id": -1},
        {"item_id": 2_147_483_648},
        {"item_id": "1"},
        {"item_id": True},
        {"item_id": 1.0},
        {"item_id": None},
        {"item_id": []},
        {"item_id": {}},
        [],
        None,
        {"item_id": 1, "is_verified_seller": True},
    ],
)
def test_simple_predict_invalid_input_never_reaches_database(client, payload):
    items = AsyncMock(spec=ItemsRepository)
    app.dependency_overrides[get_items_repository] = lambda: items
    try:
        response = client.post("/simple_predict", json=payload)
        assert response.status_code == 400
        items.get_for_prediction.assert_not_awaited()
    finally:
        app.dependency_overrides.pop(get_items_repository, None)


@pytest.mark.integration
def test_simple_predict_malformed_json(client):
    response = client.post(
        "/simple_predict", content="{", headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 400


@pytest.mark.integration
def test_simple_predict_missing_body(client):
    assert client.post("/simple_predict").status_code == 400


@pytest.mark.integration
def test_simple_predict_database_failure(client, repository, create_item):
    item_id = create_item()
    items = AsyncMock(spec=ItemsRepository)
    items.get_for_prediction.side_effect = RuntimeError("private database details")
    app.dependency_overrides[get_items_repository] = lambda: items
    try:
        response = client.post("/simple_predict", json={"item_id": item_id})
        assert response.status_code == 500
        assert response.json() == {"detail": "Internal server error"}
        assert repository.get(1) is None
    finally:
        app.dependency_overrides.pop(get_items_repository, None)


@pytest.mark.integration
def test_simple_predict_business_logic_failure(client, create_item, monkeypatch):
    item_id = create_item()

    def broken_predict(*args, **kwargs):
        raise RuntimeError("private service details")

    monkeypatch.setattr("services.simple_prediction.evaluate", broken_predict)
    response = client.post("/simple_predict", json={"item_id": item_id})
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}


@pytest.mark.parametrize(
    ("verified", "images", "expected"), [(True, 0, True), (False, 0, False), (False, 1, True)]
)
def test_simple_predict_service(verified, images, expected):
    items = AsyncMock(spec=ItemsRepository)
    items.get_for_prediction.return_value = PredictionRequest(
        item_id=10,
        seller_id=1,
        name="A",
        description="B",
        category=1,
        is_verified_seller=verified,
        images_qty=images,
    )
    repo = AsyncMock()
    conn = object()

    async def compute(item_id, source, fingerprint, callback, load):
        assert (item_id, source, fingerprint) == (10, "item", "item-v1")
        return await callback(await load(conn))

    repo.get_or_compute.side_effect = compute
    assert asyncio.run(simple_predict(10, items, repo)) is expected
    items.get_for_prediction.assert_awaited_once_with(10, connection=conn)


def test_simple_predict_service_missing_item():
    items, repo = AsyncMock(), AsyncMock()
    items.get_for_prediction.return_value = None

    async def compute(item_id, source, fingerprint, callback, load):
        return await callback(None)

    repo.get_or_compute.side_effect = compute
    with pytest.raises(ItemNotFoundError):
        asyncio.run(simple_predict(10, items, repo))
