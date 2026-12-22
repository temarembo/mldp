"""Probe recovery after the load generator has stopped; keep individual observations."""

import argparse
import json
import time
from pathlib import Path

import httpx


def probe(name):
    root = Path(__file__).resolve().parents[1]
    item_id = json.loads((root / "load/items.json").read_text())[0]
    start = time.perf_counter()
    observations = []
    good = 0
    with httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False, timeout=5) as client:
        while time.perf_counter() - start < 15:
            now = time.perf_counter()
            try:
                response = client.post("/simple_predict", json={"item_id": item_id})
                elapsed = time.perf_counter() - now
                status = response.status_code
            except httpx.HTTPError:
                elapsed = time.perf_counter() - now
                status = 0
            observations.append(
                {
                    "after_stop_seconds": time.perf_counter() - start,
                    "status": status,
                    "latency_seconds": elapsed,
                }
            )
            good = good + 1 if status == 200 and elapsed < 0.5 else 0
            if good == 3:
                break
            time.sleep(0.1)
    result = {
        "name": name,
        "recovered": good == 3,
        "three_fast_successes_seconds": time.perf_counter() - start,
        "definition": "After k6 exits, three consecutive 200 replies below 500 ms, spaced 100 ms",
        "observations": observations,
    }
    (root / f"load/results/{name}-recovery.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--name", required=True)
    a = p.parse_args()
    print(json.dumps(probe(a.name)))
