from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from dependencies import get_prediction_repository
from main import app


@pytest.mark.integration
@pytest.mark.parametrize(
    ("is_verified_seller", "images_qty", "expected"),
    [
        (True, 0, True),
        (True, 1, True),
        (False, 0, False),
        (False, 1, True),
    ],
)
def test_predict_returns_expected_decision(
    client, valid_payload, is_verified_seller, images_qty, expected, repository
):
    valid_payload["is_verified_seller"] = is_verified_seller
    valid_payload["images_qty"] = images_qty

    response = client.post("/predict", json=valid_payload)

    assert response.status_code == 200
    assert response.json() is expected
    assert repository.get(item_id=valid_payload["item_id"]) is expected


@pytest.mark.integration
@pytest.mark.parametrize(
    "field",
    [
        "seller_id",
        "is_verified_seller",
        "item_id",
        "name",
        "description",
        "category",
        "images_qty",
    ],
)
def test_predict_returns_400_when_required_field_is_missing(client, valid_payload, field):
    del valid_payload[field]

    response = client.post("/predict", json=valid_payload)

    assert response.status_code == 400
    assert any(error["loc"] == ["body", field] for error in response.json()["detail"])


@pytest.mark.integration
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("seller_id", "abc"),
        ("is_verified_seller", "true"),
        ("item_id", "abc"),
        ("name", 123),
        ("description", 123),
        ("category", "abc"),
        ("images_qty", "1"),
    ],
)
def test_predict_returns_400_when_field_has_wrong_type(client, valid_payload, field, value):
    valid_payload[field] = value

    response = client.post("/predict", json=valid_payload)

    assert response.status_code == 400
    assert any(error["loc"] == ["body", field] for error in response.json()["detail"])


@pytest.mark.integration
@pytest.mark.parametrize("is_verified_seller", [False, True])
def test_predict_returns_400_when_images_qty_is_negative(
    client, valid_payload, repository, is_verified_seller
):
    valid_payload["images_qty"] = -1
    valid_payload["is_verified_seller"] = is_verified_seller

    response = client.post("/predict", json=valid_payload)

    assert response.status_code == 400
    assert any(
        error["loc"] == ["body", "images_qty"] and error["type"] == "greater_than_equal"
        for error in response.json()["detail"]
    )
    assert repository.get(item_id=valid_payload["item_id"]) is None


@pytest.mark.integration
def test_predict_returns_400_when_json_is_malformed(client):
    response = client.post(
        "/predict",
        content="{",
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 400


@pytest.mark.integration
def test_predict_returns_500_when_service_fails(client, valid_payload, monkeypatch):
    def broken_predict(*args, **kwargs):
        raise RuntimeError("Simulated service failure")

    monkeypatch.setattr("routers.prediction.predict", broken_predict)

    response = client.post("/predict", json=valid_payload)

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}


@pytest.mark.integration
@pytest.mark.parametrize("item_id", [0, -1, 2147483648, True, 1.0])
def test_predict_rejects_ids_outside_database_range(client, valid_payload, item_id):
    valid_payload["item_id"] = item_id
    assert client.post("/predict", json=valid_payload).status_code == 400


def test_predict_without_databases(valid_payload, monkeypatch):
    repo = AsyncMock()
    repo.get_or_compute.return_value = False
    audit = AsyncMock()
    monkeypatch.setattr("routers.prediction.write_prediction_audit", audit)
    monkeypatch.setitem(app.dependency_overrides, get_prediction_repository, lambda: repo)
    http = TestClient(app)
    response = http.post("/predict", json=valid_payload)
    assert response.status_code == 200 and response.json() is False
    audit.assert_awaited_once_with(valid_payload["item_id"], False, "/predict")
    valid_payload["images_qty"] = -1
    assert http.post("/predict", json=valid_payload).status_code == 400
    repo.get_or_compute.assert_awaited_once()
