# Stress Test Suite — Event-Driven Pipeline

## Overview

27 test files containing **120+ individual stress tests** across all services,
infrastructure, and frontends. Covers concurrency, throughput, contention,
failure recovery, and performance benchmarking.

### Test Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                    MASTER RUNNERS                                │
│            run_all_tests.sh  /  run_all_tests.ps1                │
│            .github/workflows/stress-tests.yml (CI)              │
├────────┬────────┬────────┬────────┬────────┬────────┬──────────┤
│  Job   │ Outbox │  Job   │  Inte- │ Post-  │ Rabbit │ Frontend │
│  Sub-  │ Pub-   │ Worker │ gration│ greSQL │  MQ    │ Builds   │
│ mission│ lisher │(pytest)│(Python)│ Stress │ Topo-  │(Bash/PS) │
│(Jest)  │(Jest)  │        │        │        │ logy   │          │
├────────┴────────┴────────┴────────┴────────┴────────┴──────────┤
│              PERFORMANCE BENCHMARK (benchmark_pipeline.py)       │
│     Throughput · Latency percentiles · Payload sizes · Concurrency│
└──────────────────────────────────────────────────────────────────┘
```

---

## Quick Start

### Prerequisites
- Docker Desktop running
- All services up: `docker-compose up -d`

### Run Everything
```powershell
.\run_all_tests.ps1       # PowerShell
# or
./run_all_tests.sh         # Bash
```

### Run Individual Suites

```powershell
# === job-submission-service (Jest) ===
cd services\job-submission-service
npx jest tests\stress\api_stress.test.js --forceExit --verbose
npx jest tests\stress\job_service_stress.test.js --forceExit --verbose

# === outbox-publisher (Jest) ===
cd services\outbox-publisher
npx jest tests\stress\publisher_stress.test.js --forceExit --verbose
npx jest tests\stress\connection_stress.test.js --forceExit --verbose

# === job-worker (pytest) ===
cd services\job-worker
.\venv\Scripts\python.exe -m pytest tests\stress\ -v --tb=short

# === Integration ===
python tests\integration\test_full_pipeline.py
python tests\integration\test_postgres_stress.py
python tests\integration\test_rabbitmq_stress.py

# === Visualization ===
python -m pytest tests\perf\test_visualization_stress.py -v --tb=short

# === Performance Benchmark ===
python tests\perf\benchmark_pipeline.py

# === Frontend Builds ===
powershell -File tests\frontend\test_build_stress.ps1
```

---

## 1. job-submission-service Stress Tests

**Framework:** Jest (Node.js) · **Files:** 2 · **Tests:** ~20

### `tests/stress/api_stress.test.js` — API Endpoint Stress

| Test | What It Does | Expected |
|------|-------------|----------|
| `CONCURRENT_100` | 100 concurrent POST /api/jobs | All 202 Accepted |
| `CONCURRENT_500` | 500 concurrent jobs, random priorities | All 202 + 500 rows in DB |
| `OUTBOX_COUNT` | 50 jobs → verify 50 outbox rows | 1 outbox per job |
| `LARGE_PAYLOAD_70KB` | 70KB payload → offloaded to S3 | `payload_ref` set, `payload` null |
| `MAX_PAYLOAD_10MB` | 9MB payload under 10MB limit | 202 Accepted |
| `TINY_PAYLOAD` | Small payload stored inline | `payload` set, `payload_ref` null |
| `INVALID_TYPE` | Unknown job type | 400 + error details |
| `EMPTY_PAYLOAD` | Missing payload field | 400 |
| `INVALID_PRIORITY` | Priority 0 and 11 | 400 |
| `NEGATIVE_RETRIES` | maxRetries = -1 | 400 |
| `GET_AFTER_SUBMIT` | Status query after creation | 200 + status = "PENDING" |
| `LIST_PAGINATION` | 25 jobs, page=1&limit=10 | 10 items, total=25, pages=3 |
| `NOT_FOUND` | Query nonexistent UUID | 404 |
| `CONCURRENT_STATUS` | 200 simultaneous GET status | All 200 OK |
| `CORRELATION_ID` | Echoes provided X-Correlation-Id | Matches input |
| `CORRELATION_ID_UNIQUE` | 50 auto-generated correlation IDs | All unique |

### `tests/stress/job_service_stress.test.js` — Service Layer Stress

| Test | What It Does | Expected |
|------|-------------|----------|
| `ATOMIC_COMMIT` | jobs + outbox in single TX | Both rows exist |
| `ROLLBACK_ON_FAILURE` | Invalid SQL before outbox insert | 0 outbox rows |
| `CONCURRENT_ATOMIC` | 50 concurrent TXs | 50 jobs + 50 outbox |
| `CAS_UPDATE` | Version increment on status change | version = 0 → 1 |
| `CAS_CONFLICT` | Second worker claims already-PROCESSING job | 0 rows affected |
| `PRIORITY_SORT` | Insert 5 jobs priority [1,10,5,8,3] | Sorted DESC [10,8,5,3,1] |
| `STATE_TRANSITIONS` | PENDING → QUEUED → PROCESSING → COMPLETED | All succeed |
| `INVALID_TRANSITION` | PENDING → COMPLETED directly | 0 rows affected |
| `RACE_CLAIM` | 10 workers race to claim 50 jobs | Exactly 50 claimed (no duplicates) |

---

## 2. outbox-publisher Stress Tests

**Framework:** Jest (Node.js) · **Files:** 2 · **Tests:** ~15

### `tests/stress/publisher_stress.test.js` — Publisher Logic Stress

| Test | What It Does | Expected |
|------|-------------|----------|
| `LEADER_ELECTION` | 5 concurrent `pg_try_advisory_lock` | Exactly 1 acquires |
| `LOCK_RELEASE` | Acquire, release, re-acquire | All succeed |
| `SKIP_LOCKED` | 5 pollers each SELECT 25 outbox rows | 0 duplicate job_ids |
| `BATCH_SIZE_50` | 50 outbox rows, LIMIT 50 FOR UPDATE | Exactly 50 returned |
| `BATCH_LIMIT` | 200 rows, LIMIT 10 and LIMIT 100 | 10 and 100 returned |
| `PUBLISHED_FLOW` | PENDING → PUBLISHED transition | status = "PUBLISHED" |
| `FAILED_AFTER_MAX` | 4 attempts → UPDATE to 5 → FAILED | status = "FAILED", attempts=5 |
| `PUBLISHER_CONFIRM` | `createConfirmChannel()` | Channel created (or graceful ECONNREFUSED) |
| `MESSAGE_PERSISTENCE` | publish with persistent=true | Confirmed (or graceful skip) |

### `tests/stress/connection_stress.test.js` — Connection Resilience

| Test | What It Does | Expected |
|------|-------------|----------|
| `POOL_EXHAUST` | Exhaust max=5 pool, queue 6th | 6th connects after release |
| `RECONNECT_AFTER_DROP` | Query, release, query again | Both succeed |
| `QUERY_TIMEOUT` | statement_timeout=1s, pg_sleep(5) | Throws, then next query works |
| `LOCK_CONTENTION` | 20 connections, same lock key | Exactly 1 acquires |
| `LOCK_DEADLOCK_FREE` | 2 connections, different lock keys | Both acquire |
| `CONCURRENT_CONNECTIONS` | 10 simultaneous amqp.connect() | All connect (or graceful skip) |
| `CHANNEL_PER_CONNECTION` | 10 channels on 1 connection | All created (or graceful skip) |

---

## 3. job-worker Stress Tests

**Framework:** pytest (Python) · **Files:** 4 · **Tests:** ~28

### `tests/stress/test_consumer_stress.py` — Consumer Reliability

| Test | What It Does | Expected |
|------|-------------|----------|
| `test_duplicate_detection` | Insert inbox row, check duplicate | True for existing, False for new |
| `test_deduplication_under_stress` | 100 inbox entries, check all | All detected as duplicates |
| `test_claim_job_success` | CAS claim QUEUED → PROCESSING | Claimed, worker_id set |
| `test_claim_job_already_claimed` | Two workers, same job | Only first succeeds |
| `test_concurrent_claim_race` | 10 threads, 50 jobs | Exactly 50 total claimed |
| `test_cas_version_increment` | Claim → check version | version = 1 |
| `test_complete_job` | PROCESSING → COMPLETED + result | Status + result persisted |
| `test_mark_job_dead` | Mark as DEAD with error message | status = "DEAD" |
| `test_route_to_retry` | Route to retry exchange | x-retry-count incremented |
| `test_route_to_dlq` | Route to DLX exchange | x-dlq-reason header set |
| `test_full_message_cycle` | Full lifecycle: check → claim → inbox → complete | All steps pass |

### `tests/stress/test_workflow_stress.py` — AI Workflow Engine

| Test | What It Does | Expected |
|------|-------------|----------|
| `test_route_all_types` | Route all 5 job types + unknown | Correct target nodes |
| `test_validate_input_empty` | null and empty payload | "Empty payload" error |
| `test_text_summarization_mock` | Mock summarization | [DEMO MODE] prefix |
| `test_code_review_mock` | Mock code review | review + mock model |
| `test_image_analysis_mock` | Mock image analysis | [DEMO MODE] prefix |
| `test_data_extraction_mock` | Mock data extraction | extracted dict |
| `test_generic_processing` | Fallback processor | status = "processed" |
| `test_post_process` | Metadata enrichment | job_id, correlation_id, processed_at |
| `test_workflow_graph_builds` | `build_workflow()` | Compiled graph != None |
| `test_full_workflow_invoke` | `run_ai_workflow()` | Result with summary |
| `test_workflow_all_types` | All 5 job types | Each returns valid result |
| `test_workflow_concurrent_invocations` | 50 concurrent workflows via ThreadPool | All 50 succeed |

### `tests/stress/test_circuit_breaker_stress.py` — Circuit Breaker

| Test | What It Does | Expected |
|------|-------------|----------|
| `test_circuit_breaker_initial_state` | Check initial state | CLOSED, fail_counter=0 |
| `test_successful_call` | Call through breaker | Returns "ok" |
| `test_failure_trips_breaker` | Fail THRESHOLD times | State = OPEN |
| `test_circuit_breaker_rejects_when_open` | Call after tripped | CircuitBreakerError |
| `test_concurrent_failures` | 20 workers call failing function | Some get CircuitBreakerError |
| `test_success_after_failure_resets_counter` | Alternate fail/success | Counter resets |
| `test_breaker_wraps_workflow` | Workflow through breaker | Valid result |
| `test_breaker_rejects_after_many_failures` | Workflow fails THRESHOLD times | CircuitBreakerError |

### `tests/stress/test_heartbeat_stress.py` — Heartbeat Manager

| Test | What It Does | Expected |
|------|-------------|----------|
| `test_heartbeat_updates_timestamp` | Send heartbeat | heartbeat_at + locked_until renewed |
| `test_heartbeat_no_match_wrong_worker` | Wrong worker_id sends heartbeat | No UPDATE (0 rows) |
| `test_heartbeat_daemon_thread` | Start/stop daemon thread | Thread alive then dead |
| `test_heartbeat_concurrent_jobs` | 20 workers with heartbeats | All succeed |

---

## 4. Integration Pipeline Stress Tests

**Framework:** Python (unittest-style) · **Files:** 3 · **Tests:** ~23

### `tests/integration/test_full_pipeline.py`

| Test | What It Does | Expected |
|------|-------------|----------|
| `API Health Check` | GET /health | 200 + "healthy" |
| `Submit Single Job` | POST one GENERIC_JOB | 202 + jobId |
| `All Job Types` | POST all 5 job types | All 202 |
| `Concurrent Bulk Submit (200)` | 200 concurrent submits | All 202 |
| `Job Status Query` | GET /api/jobs/{id}/status | 200 + matching id |
| `List Pagination` | 15 jobs, page=1&limit=5 | 5 items |
| `Pipeline Outbox Flow` | Submit → check DB for outbox + jobs rows | Both exist |
| `RabbitMQ Topology` | Check 3 exchanges + 3 queues via MGMT API | All exist |
| `Prometheus Metrics` | Hit /metrics on all 3 services | All 200 |

### `tests/integration/test_postgres_stress.py`

| Test | What It Does | Expected |
|------|-------------|----------|
| `Concurrent Transactional Outbox (500)` | 500 concurrent atomic TXs | 500 jobs + 500 outbox |
| `Advisory Lock Contention (200)` | 200 lock attempts | Exactly 1 acquires |
| `CAS Optimistic Locking (50 workers)` | 50 workers, 1 QUEUED job | Exactly 1 claims |
| `Inbox Dedup (10 inserts)` | Same message_id 10 times | 1 row |
| `Audit Trigger (3 transitions)` | 3 status changes | 3 audit_log entries |
| `Views (3 views)` | Query v_job_queue_depth, v_outbox_stuck, v_stale_workers | All return rows |
| `Concurrent Outbox Poll (SKIP LOCKED)` | 100 rows, 10 parallel pollers | All 100 claimed |
| `Heartbeat Lease / Stale Worker` | Old heartbeat → v_stale_workers detects it | Detected |

### `tests/integration/test_rabbitmq_stress.py`

| Test | What It Does | Expected |
|------|-------------|----------|
| `Exchange Topology` | Verify 3 exchanges direct+durable | All correct |
| `Queue Topology` | Verify 3 queues quorum+DLX+TTL | All correct |
| `Bindings` | Verify 3 source→destination→routing_key | All correct |
| `Publish → Consume` | Publish to jobs.exchange, get from queue | Matching jobId |
| `Retry Queue TTL` | Publish to retry, consume from retry | Message received |
| `DLQ Routing` | Publish to DLX, consume from DLQ | Matching jobId |

---

## 5. Performance Benchmark

**File:** `tests/perf/benchmark_pipeline.py`

Outputs JSON results to `benchmark_results.json` (or `$BENCHMARK_OUTPUT`).

| Benchmark | What It Measures |
|-----------|-----------------|
| `submit_throughput` | jobs/second for 10, 50, 100, 500 concurrent submits |
| `db_write_throughput` | rows/second for 100, 500 bulk inserts |
| `latency_percentiles_ms` | P50/P75/P90/P95/P99 min/max/mean (100 requests) |
| `payload_size_throughput` | 1KB, 10KB, 50KB payload throughput |
| `concurrent_scalability` | jobs/second at 10, 50, 100 concurrent connections |

---

## 6. Visualization Stress Tests

**Framework:** pytest (Python) · **File:** 1 · **Tests:** 14

### `tests/perf/test_visualization_stress.py`

| Test | What It Does | Expected |
|------|-------------|----------|
| `test_build_static_graph` | NetworkX graph | 9+ nodes |
| `test_graph_exchange_nodes` | Exchange presence | All 3 exchanges |
| `test_graph_queue_nodes` | Queue presence | All 3 queues |
| `test_graph_all_services` | Service presence | job-submission, outbox-publisher, job-worker |
| `test_graph_infrastructure` | Infra presence | postgres, redis, minio |
| `test_graph_observability` | Obs presence | prometheus, grafana, jaeger |
| `test_orbital_positions` | All positions valid | No NaN |
| `test_core_at_origin` | RabbitMQ at (0,0,0) | ~0,0,0 |
| `test_layer_separation` | Z-axis ordering | exchanges > core, queues > exchanges, etc. |
| `test_radial_positions_exchanges` | Exchange radii | 4 ± 0.5 |
| `test_radial_positions_queues` | Queue radii | 7 ± 0.5 |
| `test_figure_creation` | Plotly figure JSON | Has data array |
| `test_figure_html_output` | Plotly figure HTML | Contains <html>, Plotly |
| `test_frame_generation` | Animation frames | 1+ frames with data |

---

## 7. Frontend Build Stress Tests

**Scripts:** Bash + PowerShell · **Checks:** 8

| Check | What It Verifies |
|-------|-----------------|
| `web-client: npm install` | Clean dependency install |
| `web-client: vite build` | Production build succeeds |
| `web-client: dist exists` | index.html + assets present |
| `web-client: dist has CSS and JS` | .css and .js asset files exist |
| `replay-interface: npm install` | Clean dependency install |
| `replay-interface: vite build` | Production build succeeds |
| `replay-interface: dist exists` | index.html present |
| `replay-interface: HTML valid` | Root div + JS asset ref present |

---

## 8. CI Configuration

**File:** `.github/workflows/stress-tests.yml`

7 parallel CI jobs:

| Job | Dependencies | Services |
|-----|-------------|----------|
| `job-submission-service-stress` | Jest | PostgreSQL |
| `outbox-publisher-stress` | Jest | PostgreSQL |
| `job-worker-stress` | pytest | PostgreSQL |
| `integration-stress` | Python | PostgreSQL + RabbitMQ |
| `visualization-stress` | pytest | None (pure Python) |
| `frontend-build-stress` | npm build | None |
| `benchmark` | Jest + Python | PostgreSQL + job-submission-service |

---

## 9. Configuration Files

| File | Purpose |
|------|---------|
| `services/job-submission-service/jest.config.js` | Jest config: 60s timeout, coverage |
| `services/outbox-publisher/jest.config.js` | Jest config: 30s timeout |
| `services/job-worker/pytest.ini` | pytest config: test discovery, markers |
| `services/job-worker/requirements-test.txt` | pytest + pytest-mock + pytest-cov |
| `run_all_tests.sh` | Bash master runner with timestamped reports |
| `run_all_tests.ps1` | PowerShell master runner |
| `.github/workflows/stress-tests.yml` | GitHub Actions CI |
| `test_reports/.gitkeep` | Output directory for test reports |

---

## Failure Remediation Guide

If tests fail, here are the most common causes and fixes:

| Symptom | Likely Cause | Fix |
|---------|-------------|-----|
| ECONNREFUSED on DB | PostgreSQL not running | `docker-compose up -d postgres` |
| ECONNREFUSED on RabbitMQ | RabbitMQ not running | `docker-compose up -d rabbitmq` |
| Jest "Cannot find module" | Dependencies not installed | `npm ci` in service directory |
| pytest ModuleNotFoundError | Dependencies not installed | `pip install -r requirements.txt` |
| CAS race tests fail | Race condition in CAS logic | Check `version` column WHERE clause |
| Advisory lock fails | Lock not released between tests | `SELECT pg_advisory_unlock(98765)` |
| Visualization NaN positions | Missing layout_engine import | Ensure all viz module files present |
| Frontend build fails | node_modules stale | Delete node_modules, `npm ci` |
