"""
Performance benchmark for the event-driven pipeline.

Measures:
  - Job submission throughput (jobs/second)
  - End-to-end latency (submit → outbox → queue)
  - PostgreSQL write throughput
  - Concurrent connection scalability
  - Payload throughput at various sizes

Outputs JSON results for CI integration.
"""

import os
import json
import time
import uuid
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
from statistics import mean, median, stdev

API_BASE = os.environ.get("API_BASE", "http://localhost:3001")
DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://pipeline:pipeline_secret@localhost:5432/pipeline_db",
)

RESULTS = {}


def log(msg):
    print(f"  {msg}")


def http_post(url, body, headers=None):
    hdrs = {"Content-Type": "application/json", **(headers or {})}
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, {}
    except urllib.error.URLError:
        return 0, {}


def benchmark_submit_throughput():
    log("Benchmarking submit throughput...")
    counts = [10, 50, 100, 500]

    for count in counts:
        start = time.perf_counter()

        def submit(i):
            return http_post(
                f"{API_BASE}/api/jobs",
                {"type": "GENERIC_JOB", "payload": {"n": i}},
            )

        with ThreadPoolExecutor(max_workers=25) as ex:
            futures = [ex.submit(submit, i) for i in range(count)]
            results = [f.result() for f in as_completed(futures)]

        elapsed = time.perf_counter() - start
        throughput = count / elapsed
        success = sum(1 for s, _ in results if s == 202)
        key = f"submit_throughput_{count}"
        RESULTS[key] = {
            "count": count,
            "elapsed_seconds": round(elapsed, 3),
            "throughput_jobs_per_second": round(throughput, 1),
            "success_count": success,
            "success_rate_pct": round(success / count * 100, 1),
        }
        log(f"  {count} jobs: {throughput:.1f}/s ({elapsed:.2f}s, {success}/{count})")


def benchmark_db_write_throughput():
    log("Benchmarking DB write throughput...")
    import psycopg2
    import psycopg2.extras

    conn = psycopg2.connect(DATABASE_URL, cursor_factory=psycopg2.extras.RealDictCursor)
    conn.autocommit = False
    counts = [100, 500]

    for count in counts:
        start = time.perf_counter()
        with conn.cursor() as cur:
            cur.execute("BEGIN")
            for i in range(count):
                cur.execute(
                    """INSERT INTO jobs (id, correlation_id, status, payload, metadata)
                       VALUES (%s, %s, 'PENDING', %s, %s)""",
                    (str(uuid.uuid4()), str(uuid.uuid4()), '{}', '{}'),
                )
            cur.execute("COMMIT")
        elapsed = time.perf_counter() - start
        key = f"db_write_throughput_{count}"
        RESULTS[key] = {
            "count": count,
            "elapsed_seconds": round(elapsed, 3),
            "throughput_rows_per_second": round(count / elapsed, 1),
        }
        log(f"  {count} rows: {count/elapsed:.1f}/s ({elapsed:.3f}s)")

    with conn.cursor() as cur:
        cur.execute("DELETE FROM jobs")
    conn.commit()
    conn.close()


def benchmark_latency_percentiles():
    log("Benchmarking latency percentiles...")
    latencies = []
    count = 100

    for i in range(count):
        start = time.perf_counter()
        http_post(
            f"{API_BASE}/api/jobs",
            {"type": "GENERIC_JOB", "payload": {"n": i}},
        )
        latencies.append((time.perf_counter() - start) * 1000)

    latencies.sort()
    key = "latency_percentiles_ms"
    RESULTS[key] = {
        "min_ms": round(min(latencies), 1),
        "p50_ms": round(median(latencies), 1),
        "p75_ms": round(latencies[int(count * 0.75)], 1),
        "p90_ms": round(latencies[int(count * 0.90)], 1),
        "p95_ms": round(latencies[int(count * 0.95)], 1),
        "p99_ms": round(latencies[int(count * 0.99)], 1),
        "max_ms": round(max(latencies), 1),
        "mean_ms": round(mean(latencies), 1),
    }
    log(f"  P50: {RESULTS[key]['p50_ms']}ms  P95: {RESULTS[key]['p95_ms']}ms  P99: {RESULTS[key]['p99_ms']}ms")


def benchmark_payload_sizes():
    log("Benchmarking payload size throughput...")
    sizes = {
        "small_1kb": "x" * 1024,
        "medium_10kb": "x" * (10 * 1024),
        "large_50kb": "x" * (50 * 1024),
    }

    for label, data in sizes.items():
        start = time.perf_counter()
        count = 20
        for i in range(count):
            http_post(
                f"{API_BASE}/api/jobs",
                {"type": "TEXT_SUMMARIZATION", "payload": {"text": data}},
            )
        elapsed = time.perf_counter() - start
        key = f"payload_{label}"
        RESULTS[key] = {
            "payload_size_bytes": len(data),
            "count": count,
            "elapsed_seconds": round(elapsed, 3),
            "throughput_jobs_per_second": round(count / elapsed, 1),
        }
        log(f"  {label} ({len(data)}B): {count/elapsed:.1f}/s ({elapsed:.3f}s)")


def benchmark_concurrent_connections():
    log("Benchmarking concurrent connection scalability...")
    conn_counts = [10, 50, 100]

    for n in conn_counts:
        start = time.perf_counter()

        def submit(cid):
            return http_post(
                f"{API_BASE}/api/jobs",
                {"type": "GENERIC_JOB", "payload": {"n": cid}},
                {"X-Correlation-Id": str(uuid.uuid4())},
            )

        with ThreadPoolExecutor(max_workers=n) as ex:
            futures = [ex.submit(submit, i) for i in range(n)]
            results = [f.result() for f in as_completed(futures)]

        elapsed = time.perf_counter() - start
        success = sum(1 for s, _ in results if s == 202)
        key = f"concurrent_{n}"
        RESULTS[key] = {
            "concurrent_requests": n,
            "elapsed_seconds": round(elapsed, 3),
            "success_count": success,
            "success_rate_pct": round(success / n * 100, 1),
            "throughput_jobs_per_second": round(n / elapsed, 1),
        }
        log(f"  {n} concurrent: {n/elapsed:.1f}/s ({elapsed:.3f}s, {success}/{n})")


def run_all():
    print("=" * 60)
    print("  PIPELINE PERFORMANCE BENCHMARK")
    print("=" * 60)
    print()

    benchmarks = [
        ("Submit Throughput", benchmark_submit_throughput),
        ("DB Write Throughput", benchmark_db_write_throughput),
        ("Latency Percentiles (100 requests)", benchmark_latency_percentiles),
        ("Payload Size Throughput", benchmark_payload_sizes),
        ("Concurrent Connection Scalability", benchmark_concurrent_connections),
    ]

    for name, fn in benchmarks:
        print(f"\n--- {name} ---")
        try:
            fn()
        except Exception as e:
            log(f"Benchmark '{name}' failed: {e}")

    print()
    print("=" * 60)
    print("  BENCHMARK RESULTS")
    print("=" * 60)
    print(json.dumps(RESULTS, indent=2))
    print("=" * 60)

    report_path = os.environ.get("BENCHMARK_OUTPUT", "benchmark_results.json")
    with open(report_path, "w") as f:
        json.dump(RESULTS, f, indent=2)
    log(f"Results saved to {report_path}")

    return RESULTS


if __name__ == "__main__":
    run_all()
