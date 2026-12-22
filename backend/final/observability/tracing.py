import json
import logging
import re
from contextvars import ContextVar
from datetime import UTC, datetime
from time import perf_counter
from uuid import uuid4

trace_id = ContextVar("trace_id", default="-")


def valid_trace(value):
    return value if value and re.fullmatch(r"[A-Za-z0-9._-]{1,128}", value) else uuid4().hex


class JSONFormatter(logging.Formatter):
    def format(self, record):
        data = {
            "time": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "trace_id": getattr(record, "trace_id", trace_id.get()),
            "message": record.getMessage(),
        }
        for field in ("event_id", "task_id", "item_id", "method", "path", "status", "duration_ms"):
            if hasattr(record, field):
                data[field] = getattr(record, field)
        if record.exc_info:
            data["exception"] = self.formatException(record.exc_info)
        return json.dumps(data, ensure_ascii=False)


def configure_logging():
    handler = logging.StreamHandler()
    handler.setFormatter(JSONFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True


class TraceMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers", []))
        request_id = valid_trace(
            headers.get(b"x-request-id", b"").decode("utf-8", errors="replace")
        )
        token = trace_id.set(request_id)
        scope.setdefault("state", {})["trace_id"] = request_id
        started = perf_counter()
        status = 500

        async def traced_send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message = dict(
                    message,
                    headers=[*message.get("headers", []), (b"x-request-id", request_id.encode())],
                )
            await send(message)

        try:
            await self.app(scope, receive, traced_send)
        finally:
            if scope["path"] not in {"/metrics", "/health/live", "/health/ready"}:
                logging.getLogger("api").info(
                    "request.completed",
                    extra={
                        "method": scope["method"],
                        "path": getattr(scope.get("route"), "path", "unmatched"),
                        "status": status,
                        "duration_ms": round((perf_counter() - started) * 1000, 3),
                    },
                )
            trace_id.reset(token)
