"""Reproducible synthetic workloads. Run after installing the package."""

import io
import json
import platform
import sqlite3
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from time import perf_counter

from PIL import Image

from anti_sherex.supervisor import Blocked, Supervisor


def frame():
    out = io.BytesIO()
    Image.new("RGB", (64, 64), "teal").save(out, "PNG")
    return out.getvalue()


def incident(root):
    # Isolate the count guard from earlier loop/idle/rate trips.
    s = Supervisor.create(
        root,
        "incident",
        {
            "limits": {"actions_without_progress": 30, "screenshots_per_minute": 30},
            "detection": {"window": 32, "repetitions": 30},
        },
    )
    payload = frame()
    baseline = sum(len(payload) for _ in range(8000))
    captures = 0

    def capture():
        nonlocal captures
        captures += 1
        return payload

    for _ in range(8000):
        try:
            s.capture(capture, len(payload))
        except Blocked:
            break
    result = s.status()
    assert result["reason"] == "screenshots_per_task" and captures == 20
    assert result["retained"] == 1 and result["storage"] == len(payload)
    return dict(
        planned=8000,
        attempted=captures + 1,
        prevented=8000 - captures,
        captured=captures,
        baseline_bytes=baseline,
        retained_bytes=result["storage"],
        before_dedup_bytes=captures * len(payload),
        reason=result["reason"],
    )


def worker(args):
    root, agent = args
    s = Supervisor(root, "concurrent")
    for i in range(25):
        key = f"{agent}-{i}"
        s.finish(s.reserve(["validate", key], agent=agent), evidence={"milestone": key})
    return 25


def main(root):
    s = Supervisor.create(root, "productive")

    def workload(s):
        count = 0
        start = perf_counter()
        for i in range(100):
            ticket = s.reserve(["tests"]) if s else None
            failures = sum(j > i for j in range(100))
            if s:
                s.finish(ticket, evidence={"failures": failures})
            count += 1
        return count, perf_counter() - start

    _, raw = workload(None)
    count, guarded = workload(s)
    assert s.status()["state"] == "CLOSED" and count == 100
    loop = Supervisor.create(root, "loop")
    start = perf_counter()
    for _ in range(100):
        try:
            loop.finish(loop.reserve(["retry"]))
        except Blocked:
            break
    latency = perf_counter() - start
    denied_at = loop.status()["tool_calls"] + 1
    assert denied_at == 3 and loop.status()["reason"] == "repeated_exact"
    parallel = Supervisor.create(
        root, "concurrent", {"limits": {"consecutive_failures": 5}}
    )
    agents = ["root", *(parallel.spawn() for _ in range(3))]
    start = perf_counter()
    with ProcessPoolExecutor(4) as pool:
        total = sum(pool.map(worker, [(root, a) for a in agents]))
    elapsed = perf_counter() - start
    assert total == parallel.status()["tool_calls"] == 100
    return dict(
        platform=platform.system(),
        machine=platform.machine(),
        python=platform.python_version(),
        sqlite=sqlite3.sqlite_version,
        incident=incident(root),
        productive_actions=count,
        interruptions=100 - count,
        raw_ms=raw * 1000,
        supervised_ms=guarded * 1000,
        overhead_ms_per_action=(guarded - raw) * 10,
        loop_denied_at=denied_at,
        loop_ms=latency * 1000,
        concurrent_actions_per_second=total / elapsed,
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        print(json.dumps(main(Path(root).resolve()), indent=2))
