import asyncio
from unittest.mock import AsyncMock, Mock
import pytest
from services.prediction import evaluate, predict
from models.prediction import PredictionRequest


@pytest.mark.parametrize(('verified','images','expected'),
                         [(True,0,True),(True,1,True),(False,0,False),(False,1,True)])
def test_model_rule_and_delay(verified, images, expected, model_sleep, monkeypatch):
    uniform = Mock(return_value=2.5)
    monkeypatch.setattr('services.prediction.uniform', uniform)
    assert asyncio.run(evaluate(verified, images)) is expected
    uniform.assert_called_once_with(0.1, 6.0)
    model_sleep.assert_awaited_once_with(2.5)


def test_payload_service_uses_all_fields_in_fingerprint(valid_payload):
    repo = AsyncMock()
    repo.get_or_compute.return_value = True
    ad = PredictionRequest(**valid_payload)
    assert asyncio.run(predict(ad, repo)) is True
    first = repo.get_or_compute.await_args.args
    assert first[:2] == (10, 'payload')
    ad.description = 'changed'
    asyncio.run(predict(ad, repo))
    assert repo.get_or_compute.await_args.args[2] != first[2]
