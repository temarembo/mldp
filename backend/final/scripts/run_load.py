"""Run k6 and save both its summary and the same PromQL used by the dashboard."""

import argparse
import json
import subprocess
import time
from pathlib import Path

import httpx

from scripts.recovery import probe

ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--name", required=True)
    p.add_argument("--rate", required=True, type=int)
    p.add_argument("--duration", default="30s")
    a = p.parse_args()
    if not a.name.replace("-", "").replace("_", "").isalnum():
        p.error("name must be alphanumeric")
    results = ROOT / "load/results"
    results.mkdir(exist_ok=True)
    subprocess.run(
        [
            "docker",
            "compose",
            "run",
            "--rm",
            "-T",
            "--user",
            "0",
            "--entrypoint",
            "chown",
            "k6",
            "12345:12345",
            "/results",
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )
    started = time.time()
    command = [
        "docker",
        "compose",
        "run",
        "--rm",
        "-T",
        "k6",
        "run",
        f"--summary-export=/results/{a.name}.json",
        "-e",
        f"RATE={a.rate}",
        "-e",
        f"DURATION={a.duration}",
        "/scripts/k6.js",
    ]
    with (results / f"{a.name}.log").open("w") as log:
        run = subprocess.run(command, check=False, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
    ended = time.time()
    recovery = probe(a.name)
    if run.returncode not in (0, 99):
        raise RuntimeError(f"k6 failed with {run.returncode}; inspect log")
    raw = subprocess.check_output(
        [
            "docker",
            "run",
            "--rm",
            "-v",
            "mldp-final_load_results:/results:ro",
            "alpine:3.22",
            "cat",
            f"/results/{a.name}.json",
        ]
    )
    summary = json.loads(raw)
    (results / f"{a.name}-k6.json").write_text(json.dumps(summary, indent=2) + "\n")
    # Wait for the next scrape, then evaluate the exact completed-run interval.
    time.sleep(6)
    window = max(10, int(ended - started))
    expressions = {
        "cache_hit_ratio": f'sum(increase(cache_requests_total{{job="api",result="hit"}}[{window}s]))/clamp_min(sum(increase(cache_requests_total{{job="api",result=~"hit|miss|error"}}[{window}s])),1)',
        "api_cpu_cores": f'rate(app_process_cpu_seconds_total{{job="api"}}[{window}s])',
        "pool_in_use_max": f'max_over_time(db_pool_connections_in_use{{job="api"}}[{window}s])',
        "acquire_p99_seconds": f'histogram_quantile(.99,sum by(le)(rate(db_pool_acquire_duration_seconds_bucket{{job="api"}}[{window}s])))',
        "pool_acquire_failures": f'sum(increase(db_pool_acquire_failures_total{{job="api"}}[{window}s]))',
        "pool_waiters_max": f'max_over_time(db_pool_waiters{{job="api"}}[{window}s])',
        "loop_lag_max_seconds": f'max_over_time(app_event_loop_lag_seconds{{job="api"}}[{window}s])',
    }
    observed = {}
    with httpx.Client(trust_env=False) as client:
        for name, query in expressions.items():
            r = client.get(
                "http://127.0.0.1:9090/api/v1/query", params={"query": query, "time": ended}
            ).json()
            if r["status"] != "success":
                raise RuntimeError(r)
            observed[name] = r["data"]["result"]
    metrics = summary["metrics"]
    result = {
        "name": a.name,
        "requested_rate": a.rate,
        "duration": a.duration,
        "started_at": started,
        "ended_at": ended,
        "k6_exit_code": run.returncode,
        "recovery": recovery,
        "metrics": metrics,
        "prometheus": observed,
        "promql": expressions,
    }
    (results / f"{a.name}.json").write_text(json.dumps(result, indent=2) + "\n")
    print(
        json.dumps(
            {
                "name": a.name,
                "k6_exit_code": run.returncode,
                "requests": metrics["http_reqs"],
                "duration": metrics["http_req_duration"],
                "slo_errors": metrics["slo_5xx"],
                "latency_bad": metrics["slo_latency_bad"],
                "observed": observed,
            }
        )
    )


if __name__ == "__main__":
    main()
