"""Run the three local processes together and forward shutdown signals."""

import signal
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    commands = {
        "api": [
            "uvicorn",
            "main:app",
            "--host",
            "0.0.0.0",
            "--port",
            "8000",
            "--no-access-log",
            "--log-config",
            "observability/logging.json",
        ],
        "relay": ["jobs.outbox_relay"],
        "worker": ["jobs.moderation_worker"],
    }
    stopping = False

    def stop(signum, frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    with ExitStack() as stack:
        processes = {}
        try:
            for name, args in commands.items():
                log = stack.enter_context((ROOT / f"logs-{name}.jsonl").open("a"))
                processes[name] = subprocess.Popen(
                    [sys.executable, "-m", *args],
                    cwd=ROOT,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            print(
                "API http://127.0.0.1:8000/docs · Grafana http://127.0.0.1:3000/d/moderation",
                flush=True,
            )
            while not stopping:
                for name, proc in processes.items():
                    if proc.poll() is not None:
                        raise SystemExit(f"{name} exited, see logs-{name}.jsonl")
                time.sleep(0.3)
        finally:
            for proc in processes.values():
                if proc.poll() is None:
                    proc.terminate()
            for proc in processes.values():
                proc.wait()


if __name__ == "__main__":
    main()
