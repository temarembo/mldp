import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from settings import ROOT

logger = logging.getLogger(__name__)


def write_prediction_audit(item_id: int, result: bool, endpoint: str):
    # Best effort only: this task must never change an already computed response.
    try:
        path = Path(os.getenv("AUDIT_LOG_PATH", str(ROOT / "logs/predictions.jsonl")))
        path.parent.mkdir(parents=True, exist_ok=True)
        record = dict(time=datetime.now(timezone.utc).isoformat(), item_id=item_id,
                      result=result, endpoint=endpoint)
        with path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        logger.exception("Could not append prediction audit")
