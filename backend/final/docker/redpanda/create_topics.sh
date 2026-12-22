#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
for topic in moderation.requests moderation.requests.dlq; do
    if docker compose exec -T redpanda rpk topic describe "$topic" -X brokers=redpanda:29092 >/dev/null 2>&1; then
        continue
    fi
    partitions=3
    if [ "$topic" = moderation.requests.dlq ]; then partitions=1; fi
    docker compose exec -T redpanda rpk topic create "$topic" -p "$partitions" -X brokers=redpanda:29092
done
