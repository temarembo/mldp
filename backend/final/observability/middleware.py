from time import perf_counter

from observability.metrics import http_duration, http_requests, in_flight


class MetricsMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].rstrip("/") in {
            "/metrics",
            "/health/live",
            "/health/ready",
        }:
            return await self.app(scope, receive, send)
        status = 500
        started = perf_counter()
        finished = False
        in_flight.inc()

        def finish():
            nonlocal finished
            if finished:
                return
            finished = True
            path = getattr(scope.get("route"), "path", "unmatched")
            http_requests.labels(scope["method"], path, str(status)).inc()
            http_duration.labels(scope["method"], path).observe(perf_counter() - started)
            in_flight.dec()

        async def record_send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body", False):
                # Audit BackgroundTasks run after delivery; they must not inflate
                # the user's latency SLI or HTTP in-flight gauge.
                finish()

        try:
            await self.app(scope, receive, record_send)
        except Exception:
            status = 500
            raise
        finally:
            finish()
