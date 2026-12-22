import json
import logging
import os
from datetime import UTC, datetime
from pathlib import Path

from observability.tracing import trace_id
from settings import ROOT

logger = logging.getLogger(__name__)


def write_prediction_audit(item_id: int, result: bool, endpoint: str):
    # Best effort only: this task must never change an already computed response.
    try:
        path = Path(os.getenv("AUDIT_LOG_PATH", str(ROOT / "logs/predictions.jsonl")))
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "time": datetime.now(UTC).isoformat(),
            "item_id": item_id,
            "result": result,
            "endpoint": endpoint,
            "trace_id": trace_id.get(),
        }
        with path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        logger.exception("Could not append prediction audit")
