from prometheus_client import Counter, Gauge, Histogram

# Milliseconds distinguish cache hits; buckets through 10 s cover the original
# 6-second model and timeout boundary. The 0.5 bucket is our latency SLI.
HTTP_BUCKETS = (0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 3, 6, 10)
http_requests = Counter("http_requests_total", "HTTP responses", ["method", "path", "status"])
http_duration = Histogram(
    "http_request_duration_seconds", "HTTP latency", ["method", "path"], buckets=HTTP_BUCKETS
)
in_flight = Gauge("http_in_flight_requests", "Requests in progress")
model_predictions = Counter("model_predictions_total", "Actual model calls", ["result"])
model_duration = Histogram(
    "model_prediction_duration_seconds", "Model latency", buckets=HTTP_BUCKETS
)
cache_requests = Counter(
    "cache_requests_total", "Logical cache lookups or Redis errors", ["result"]
)
messages = Counter("moderation_messages_total", "Processed moderation messages", ["status"])
retries = Counter("moderation_retries_total", "Temporary errors actually retried")
dlq = Counter("moderation_dlq_total", "Acknowledged DLQ sends")
task_e2e = Histogram(
    "moderation_task_e2e_seconds",
    "Task creation to committed final result",
    buckets=(0.1, 0.25, 0.5, 1, 2, 3, 6, 10, 30, 60, 120, 300, 600),
)
outbox_unpublished = Gauge("outbox_unpublished", "Unpublished outbox rows")
outbox_oldest = Gauge("outbox_oldest_unpublished_age_seconds", "Age of oldest unpublished row")
db_in_use = Gauge("db_pool_connections_in_use", "Pool connections borrowed by this process")
db_acquire_duration = Histogram(
    "db_pool_acquire_duration_seconds",
    "Pool acquisition wait",
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.2, 0.5, 1),
)

from time import process_time

app_cpu = Gauge("app_process_cpu_seconds_total", "CPU seconds of this process")
app_cpu.set_function(process_time)
event_loop_lag = Gauge("app_event_loop_lag_seconds", "Most recent event loop scheduling delay")

model_in_flight = Gauge("model_in_flight", "Synchronous model calls in progress")
model_rejected = Counter("model_rejected_total", "Synchronous calls rejected by model bulkhead")

# Initialize the bounded label sets, so dashboards show zero before first error.
for result in ("ok", "violation", "error", "timeout"):
    model_predictions.labels(result)
for result in ("hit", "miss", "error"):
    cache_requests.labels(result)
for status in ("completed", "duplicate", "failed"):
    messages.labels(status)

db_waiters = Gauge("db_pool_waiters", "Coroutines waiting to acquire a DB connection")
db_acquire_failures = Counter("db_pool_acquire_failures_total", "DB pool acquisition failures")
