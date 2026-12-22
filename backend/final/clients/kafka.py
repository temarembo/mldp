"""Kafka factories are invoked inside the process event loop."""

import os

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer

from settings import REQUESTS_TOPIC, kafka_servers


def create_producer():
    return AIOKafkaProducer(
        bootstrap_servers=kafka_servers(), enable_idempotence=True, request_timeout_ms=5000
    )


def create_consumer():
    return AIOKafkaConsumer(
        REQUESTS_TOPIC,
        bootstrap_servers=kafka_servers(),
        group_id=os.getenv("KAFKA_GROUP_ID", "moderation-worker"),
        enable_auto_commit=False,
        auto_offset_reset="earliest",
        max_poll_interval_ms=300000,
    )
