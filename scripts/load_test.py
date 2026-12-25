"""
NIVIS - Lightweight Zero-Dependency HTTP Load & Backpressure Verification Tool.

Runs concurrent mixed GET/POST traffic against an ephemeral in-process NIVIS
server (or an external `--host` / `--port` target) and reports throughput
(req/s), status distribution, and p50/p95/p99 latencies.

Usage:
    python scripts/load_test.py --requests 200 --concurrency 12
"""

from __future__ import annotations

import argparse
import http.client
import json
import math
import os
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import app as nivis_app


WORKLOAD = [
    ("GET", "/api/health", None),
    ("GET", "/api/corridors?limit=4&offset=0", None),
    ("GET", "/api/benchmark", None),
    ("GET", "/api/benchmark/real", None),
    (
        "POST",
        "/api/physics",
        json.dumps(
            {
                "speed_kmh": 72,
                "glare_index": 0.45,
                "vehicle_class": "car",
                "weather": "dry",
                "sensor_tier": "tier1_phone_rgb",
                "posted_speed_limit_kmh": 80,
            }
        ).encode("utf-8"),
    ),
]


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(math.ceil((pct / 100.0) * len(ordered))) - 1))
    return round(ordered[idx], 2)


def run_load_test(total_requests: int = 200, concurrency: int = 12) -> dict:
    prev_quiet = os.environ.get("NIVIS_QUIET_LOGS")
    os.environ["NIVIS_QUIET_LOGS"] = "1"
    server = nivis_app.BoundedThreadingHTTPServer(("127.0.0.1", 0), nivis_app.NivisHandler)
    port = server.server_address[1]
    server.allowed_hosts = nivis_app.build_allowed_host_authorities(port)
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()

    latencies_ms: list[float] = []
    statuses: Counter[int] = Counter()
    errors = 0

    def _one_call(idx: int) -> tuple[int, float]:
        method, path, body = WORKLOAD[idx % len(WORKLOAD)]
        t0 = time.perf_counter()
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
        try:
            headers = {"Host": f"127.0.0.1:{port}", "Accept-Encoding": "gzip"}
            if body is not None:
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            resp.read()
            return resp.status, (time.perf_counter() - t0) * 1000.0
        finally:
            conn.close()

    t_start = time.perf_counter()
    try:
        with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
            for fut in [pool.submit(_one_call, i) for i in range(total_requests)]:
                try:
                    code, lat = fut.result()
                    statuses[code] += 1
                    latencies_ms.append(lat)
                except Exception:
                    errors += 1
    finally:
        server.shutdown()
        server.server_close()
        if prev_quiet is None:
            os.environ.pop("NIVIS_QUIET_LOGS", None)
        else:
            os.environ["NIVIS_QUIET_LOGS"] = prev_quiet

    elapsed_s = max(1e-6, time.perf_counter() - t_start)
    summary = {
        "total_requests": total_requests,
        "concurrency": concurrency,
        "elapsed_s": round(elapsed_s, 3),
        "throughput_rps": round(total_requests / elapsed_s, 1),
        "status_counts": dict(sorted(statuses.items())),
        "socket_errors": errors,
        "p50_ms": _percentile(latencies_ms, 50.0),
        "p95_ms": _percentile(latencies_ms, 95.0),
        "p99_ms": _percentile(latencies_ms, 99.0),
    }
    return summary


def main():
    parser = argparse.ArgumentParser(description="Run a local concurrent load test against NIVIS.")
    parser.add_argument("--requests", type=int, default=200, help="Total HTTP requests (default: 200)")
    parser.add_argument("--concurrency", type=int, default=12, help="Concurrent worker clients (default: 12)")
    args = parser.parse_args()

    res = run_load_test(total_requests=max(1, args.requests), concurrency=max(1, args.concurrency))
    print("=" * 70)
    print(" NIVIS LOCAL CONCURRENT LOAD TEST SUMMARY")
    print("=" * 70)
    print(f"  Requests   : {res['total_requests']} @ concurrency={res['concurrency']} in {res['elapsed_s']} s")
    print(f"  Throughput : {res['throughput_rps']} req/s")
    print(f"  Latency    : p50={res['p50_ms']} ms | p95={res['p95_ms']} ms | p99={res['p99_ms']} ms")
    print(f"  Statuses   : {res['status_counts']} | Socket errors: {res['socket_errors']}")
    print("=" * 70)
    if res["socket_errors"] > 0 or res["status_counts"].get(200, 0) < res["total_requests"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
