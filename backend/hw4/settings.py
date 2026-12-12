import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REQUESTS_TOPIC = "moderation.requests"
DLQ_TOPIC = "moderation.requests.dlq"


def kafka_servers():
    return os.getenv("KAFKA_BOOTSTRAP_SERVERS", "127.0.0.1:9092")
