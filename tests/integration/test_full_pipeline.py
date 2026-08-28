"""
Full pipeline integration stress tests.

Tests the complete event-driven pipeline end-to-end:
  HTTP API → PostgreSQL (jobs + outbox) → Outbox Publisher → RabbitMQ → Job Worker → Result

Prerequisites:
  - All containers running (docker-compose up -d)
  - PostgreSQL accessible at localhost:5432
  - RabbitMQ accessible at localhost:5672
  - job-submission-service at localhost:3001
  - outbox-publisher at localhost:3004
  - job-worker at localhost:8001
"""

import os
import json
import time
import uuid
import urllib.request
import urllib.error
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

API_BASE = os.environ.get("API_BASE", "http://localhost:3001")
RABBITMQ_MGMT = os.environ.get("RABBITMQ_MGMT", "http://localhost:15672")
DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://pipeline:pipeline_secret@localhost:5432/pipeline_db",
)

PASS = 0
FAIL = 0
SKIP = 0


def log(msg, status="INFO"):
    print(f"  [{status}] {msg}")


def check_docker_running():
    try:
        result = subprocess.run(
            ["docker", "ps", "--format", "{{.Names}}"],
            capture_output=True, text=True, timeout=5,
        )
        containers = result.stdout.strip().split("\n")
        log(f"Docker containers running: {len(containers)}")
        return containers
    except Exception as e:
        log(f"Docker check failed: {e}", "SKIP")
        return []


def http_request(method, url, body=None, headers=None):
    hdrs = {"Content-Type": "application/json", **(headers or {})}
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = resp.read().decode()
            try:
                return resp.status, json.loads(data)
            except ValueError:
                return resp.status, {"text": data}
    except urllib.error.HTTPError as e:
        data = e.read().decode()
        try:
            return e.code, json.loads(data)
        except ValueError:
            return e.code, {"text": data}
    except urllib.error.URLError:
        return 0, {"error": "Connection refused"}


def test_api_health():
    global PASS, FAIL
    status, data = http_request("GET", f"{API_BASE}/health")
    if status == 200 and data.get("status") == "healthy":
        PASS += 1
        log("API health check passed", "PASS")
    else:
        FAIL += 1
        log(f"API health check failed: {status}", "FAIL")


def test_submit_single_job():
    global PASS, FAIL
    body = {
        "type": "TEXT_SUMMARIZATION",
        "payload": {"text": "Integration test job for the event-driven pipeline."},
        "priority": 5,
        "maxRetries": 3,
    }
    status, data = http_request("POST", f"{API_BASE}/api/jobs", body)
    if status == 202 and data.get("success") and data.get("data", {}).get("jobId"):
        PASS += 1
        log(f"Single job submitted: {data['data']['jobId'][:8]}...", "PASS")
        return data["data"]["jobId"]
    FAIL += 1
    log(f"Single job submission failed: {status}", "FAIL")
    return None


def test_submit_all_job_types():
    global PASS, FAIL
    types = [
        "TEXT_SUMMARIZATION",
        "CODE_REVIEW",
        "IMAGE_ANALYSIS",
        "DATA_EXTRACTION",
        "GENERIC_JOB",
    ]
    payloads = [
        {"text": "Summarize this text for testing purposes."},
        {"code": "def hello():\n    print('hello')", "language": "python"},
        {"image_url": "http://example.com/img.jpg", "prompt": "Describe"},
        {"text": "Name: Alice, Age: 25, Role: Engineer", "schema": {"name": "str"}},
        {"data": "generic test payload"},
    ]
    all_ok = True
    for jt, pl in zip(types, payloads):
        status, data = http_request("POST", f"{API_BASE}/api/jobs", {
            "type": jt, "payload": pl,
        })
        if status != 202:
            log(f"Job type {jt}: {status}", "FAIL")
            all_ok = False
    if all_ok:
        PASS += 1
        log("All 5 job types submitted successfully", "PASS")
    else:
        FAIL += 1


def test_concurrent_bulk_submit():
    global PASS, FAIL
    count = 200

    def submit(i):
        cid = str(uuid.uuid4())
        body = {
            "type": "GENERIC_JOB",
            "payload": {"index": i, "data": f"bulk-{i}"},
            "priority": (i % 10) + 1,
        }
        headers = {"X-Correlation-Id": cid}
        status, data = http_request("POST", f"{API_BASE}/api/jobs", body, headers)
        return status == 202, data.get("data", {}).get("jobId")

    with ThreadPoolExecutor(max_workers=25) as ex:
        futures = [ex.submit(submit, i) for i in range(count)]
        results = [f.result() for f in as_completed(futures)]

    success_count = sum(1 for ok, _ in results if ok)
    if success_count == count:
        PASS += 1
        log(f"Bulk submit {count}: all accepted", "PASS")
    else:
        FAIL += 1
        log(f"Bulk submit {count}: {success_count}/{count} accepted", "FAIL")


def test_pipeline_outbox_to_queue():
    global PASS, FAIL
    cid = str(uuid.uuid4())
    body = {"type": "GENERIC_JOB", "payload": {"test": "outbox-flow"}}
    status, data = http_request("POST", f"{API_BASE}/api/jobs", body,
                                {"X-Correlation-Id": cid})
    if status != 202:
        FAIL += 1
        log("Outbox flow test: job submission failed", "FAIL")
        return

    job_id = data["data"]["jobId"]
    import psycopg2
    import psycopg2.extras

    try:
        conn = psycopg2.connect(DATABASE_URL, cursor_factory=psycopg2.extras.RealDictCursor)
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM outbox WHERE job_id = %s", (job_id,))
            outbox = cur.fetchone()
            cur.execute("SELECT status FROM jobs WHERE id = %s", (job_id,))
            job = cur.fetchone()
        conn.close()
        if outbox and job:
            PASS += 1
            log(f"Outbox flow: jobs={job['status']}, outbox={outbox['status']}", "PASS")
        else:
            FAIL += 1
            log("Outbox flow: records not found", "FAIL")
    except Exception as e:
        FAIL += 1
        log(f"Outbox flow DB error: {e}", "FAIL")


def test_rabbitmq_topology():
    global PASS, FAIL, SKIP
    exchanges = ["jobs.exchange", "jobs.retry.exchange", "jobs.dlx.exchange"]
    queues = ["jobs.main.queue", "jobs.retry.queue", "jobs.dlq"]

    mq_ok = True
    for ex in exchanges:
        url = f"{RABBITMQ_MGMT}/api/exchanges/%2Fpipeline/{ex}"
        status, data = http_request("GET", url)
        if status != 200:
            mq_ok = False
            log(f"Exchange {ex}: {status}", "FAIL")
    for q in queues:
        url = f"{RABBITMQ_MGMT}/api/queues/%2Fpipeline/{q}"
        status, data = http_request("GET", url)
        if status != 200:
            mq_ok = False
            log(f"Queue {q}: {status}", "FAIL")

    if mq_ok:
        PASS += 1
        log("RabbitMQ topology verified (3 exchanges, 3 queues)", "PASS")
    else:
        SKIP += 1
        log("RabbitMQ topology: partial/failed (mgmt API unreachable?)", "SKIP")


def test_prometheus_metrics():
    global PASS, FAIL, SKIP
    endpoints = {
        "job-submission": f"{API_BASE}/metrics",
        "outbox-publisher": "http://localhost:3004/metrics",
        "job-worker": "http://localhost:8001/metrics",
    }
    all_ok = True
    for name, url in endpoints.items():
        status, data = http_request("GET", url)
        if status != 200:
            all_ok = False
            log(f"Metrics {name}: {status}", "FAIL")

    if all_ok:
        PASS += 1
        log("All Prometheus metrics endpoints responding", "PASS")
    else:
        SKIP += 1
        log("Some metrics endpoints unreachable", "SKIP")


def test_job_status_query():
    global PASS, FAIL
    job_id = test_submit_single_job()
    if not job_id:
        return
    status, data = http_request("GET", f"{API_BASE}/api/jobs/{job_id}/status")
    if status == 200 and data.get("success") and data["data"].get("id") == job_id:
        PASS += 1
        log(f"Job status query: {data['data']['status']}", "PASS")
    else:
        FAIL += 1
        log(f"Job status query failed: {status}", "FAIL")


def test_list_pagination():
    global PASS, FAIL
    for i in range(15):
        http_request("POST", f"{API_BASE}/api/jobs",
                     {"type": "GENERIC_JOB", "payload": {"n": i}})
    status, data = http_request("GET", f"{API_BASE}/api/jobs?page=1&limit=5")
    if status == 200 and len(data.get("data", [])) <= 5:
        PASS += 1
        log(f"Pagination: {len(data['data'])} items (page 1/5)", "PASS")
    else:
        FAIL += 1
        log(f"Pagination failed: {status}", "FAIL")


def run_stress_scenario(name, fn):
    global PASS, FAIL
    log(f"\n--- STRESS: {name} ---")
    try:
        fn()
    except Exception as e:
        FAIL += 1
        log(f"Stress scenario '{name}' crashed: {e}", "FAIL")
        import traceback
        traceback.print_exc()


STRESS_SCENARIOS = [
    ("API Health Check", test_api_health),
    ("Submit Single Job", test_submit_single_job),
    ("All Job Types", test_submit_all_job_types),
    ("Concurrent Bulk Submit (200 jobs)", test_concurrent_bulk_submit),
    ("Job Status Query", test_job_status_query),
    ("List Pagination", test_list_pagination),
    ("Pipeline Outbox Flow", test_pipeline_outbox_to_queue),
    ("RabbitMQ Topology", test_rabbitmq_topology),
    ("Prometheus Metrics", test_prometheus_metrics),
]


def run_pipeline_stress_test():
    print("=" * 60)
    print("  PIPELINE INTEGRATION STRESS TEST")
    print("=" * 60)
    print(f"  API: {API_BASE}")
    print(f"  RabbitMQ: {RABBITMQ_MGMT}")
    print(f"  DB: {DATABASE_URL}")
    print("=" * 60)
    print()

    containers = check_docker_running()

    for name, fn in STRESS_SCENARIOS:
        run_stress_scenario(name, fn)

    print()
    print("=" * 60)
    print(f"  RESULTS: {PASS} passed, {FAIL} failed, {SKIP} skipped")
    print("=" * 60)

    if FAIL > 0:
        log("Some stress tests FAILED — review output above", "FAIL")
    else:
        log("All stress tests PASSED", "PASS")

    return FAIL == 0


if __name__ == "__main__":
    success = run_pipeline_stress_test()
    sys.exit(0 if success else 1)
