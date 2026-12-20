import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REQUESTS_TOPIC = "moderation.requests"
DLQ_TOPIC = "moderation.requests.dlq"


def kafka_servers():
    return os.getenv("KAFKA_BOOTSTRAP_SERVERS", "127.0.0.1:9094")


from dataclasses import dataclass
import math


@dataclass(frozen=True)
class ModelSettings:
    delay_min: float
    delay_max: float
    failure_rate: float
    timeout: float


def model_settings():
    cfg = ModelSettings(float(os.getenv('MODEL_DELAY_MIN_S', '0.1')),
                        float(os.getenv('MODEL_DELAY_MAX_S', '6')),
                        float(os.getenv('MODEL_FAILURE_RATE', '0')),
                        float(os.getenv('MODEL_TIMEOUT_S', '3')))
    if not all(math.isfinite(v) for v in (cfg.delay_min,cfg.delay_max,cfg.failure_rate,cfg.timeout)):
        raise ValueError('Model settings must be finite')
    if not (0 <= cfg.delay_min <= cfg.delay_max and 0 <= cfg.failure_rate <= 1 and cfg.timeout > 0):
        raise ValueError('Invalid model delay, failure rate or timeout')
    return cfg


def pool_timeout():
    return float(os.getenv('DB_ACQUIRE_TIMEOUT_S', '0.2'))
