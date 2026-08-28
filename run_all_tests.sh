#!/bin/bash
# ============================================================
#  MASTER STRESS TEST RUNNER — Event-Driven Pipeline
#  Runs ALL stress tests across every service.
# ============================================================
set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
REPORT_DIR="$SCRIPT_DIR/test_reports/$TIMESTAMP"
PASS=0
FAIL=0
TOTAL=0

mkdir -p "$REPORT_DIR"

GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m'

header() {
    echo -e "\n${CYAN}=============================================="
    echo -e "  $1"
    echo -e "==============================================${NC}"
}

pass() {
    echo -e "  ${GREEN}[PASS]${NC} $1"
    PASS=$((PASS + 1))
    TOTAL=$((TOTAL + 1))
}

fail() {
    echo -e "  ${RED}[FAIL]${NC} $1"
    FAIL=$((FAIL + 1))
    TOTAL=$((TOTAL + 1))
}

run_test() {
    local name="$1"
    local cmd="$2"
    echo ""
    echo -e "  ${YELLOW}>>>${NC} $name"
    if eval "$cmd" 2>&1 | tee -a "$REPORT_DIR/${name//\//_}.log"; then
        pass "$name"
    else
        fail "$name"
    fi
}

# ─── Service: job-submission-service (Jest) ───────────────────
header "STRESS: job-submission-service (Jest)"

run_test "job-submission: API stress" \
    "cd '$SCRIPT_DIR/services/job-submission-service' && npx jest tests/stress/api_stress.test.js --forceExit --verbose 2>&1"

run_test "job-submission: Job service stress" \
    "cd '$SCRIPT_DIR/services/job-submission-service' && npx jest tests/stress/job_service_stress.test.js --forceExit --verbose 2>&1"

# ─── Service: outbox-publisher (Jest) ─────────────────────────
header "STRESS: outbox-publisher (Jest)"

run_test "outbox-publisher: Publisher stress" \
    "cd '$SCRIPT_DIR/services/outbox-publisher' && npx jest tests/stress/publisher_stress.test.js --forceExit --verbose 2>&1"

run_test "outbox-publisher: Connection stress" \
    "cd '$SCRIPT_DIR/services/outbox-publisher' && npx jest tests/stress/connection_stress.test.js --forceExit --verbose 2>&1"

# ─── Service: job-worker (pytest) ─────────────────────────────
header "STRESS: job-worker (pytest)"

run_test "job-worker: Consumer stress" \
    "cd '$SCRIPT_DIR/services/job-worker' && python -m pytest tests/stress/test_consumer_stress.py -v --tb=short 2>&1"

run_test "job-worker: Workflow stress" \
    "cd '$SCRIPT_DIR/services/job-worker' && python -m pytest tests/stress/test_workflow_stress.py -v --tb=short 2>&1"

run_test "job-worker: Circuit breaker stress" \
    "cd '$SCRIPT_DIR/services/job-worker' && python -m pytest tests/stress/test_circuit_breaker_stress.py -v --tb=short 2>&1"

run_test "job-worker: Heartbeat stress" \
    "cd '$SCRIPT_DIR/services/job-worker' && python -m pytest tests/stress/test_heartbeat_stress.py -v --tb=short 2>&1"

# ─── Integration Tests ──────────────────────────────────────────
header "STRESS: Integration"

run_test "integration: Full pipeline" \
    "cd '$SCRIPT_DIR' && python tests/integration/test_full_pipeline.py 2>&1"

run_test "integration: PostgreSQL stress" \
    "cd '$SCRIPT_DIR' && python tests/integration/test_postgres_stress.py 2>&1"

run_test "integration: RabbitMQ topology stress" \
    "cd '$SCRIPT_DIR' && python tests/integration/test_rabbitmq_stress.py 2>&1"

# ─── Visualization Tests ───────────────────────────────────────
header "STRESS: Visualization"

run_test "viz: Graph builder + layout + renderer" \
    "cd '$SCRIPT_DIR' && python -m pytest tests/perf/test_visualization_stress.py -v --tb=short 2>&1"

# ─── Frontend Build Tests ──────────────────────────────────────
header "STRESS: Frontend builds"

run_test "frontend: Build stress" \
    "cd '$SCRIPT_DIR' && bash tests/frontend/test_build_stress.sh 2>&1"

# ─── Performance Benchmark ──────────────────────────────────────
header "PERFORMANCE BENCHMARK"

run_test "perf: Pipeline benchmark" \
    "cd '$SCRIPT_DIR' && BENCHMARK_OUTPUT='$REPORT_DIR/benchmark_results.json' python tests/perf/benchmark_pipeline.py 2>&1"

# ─── Summary ────────────────────────────────────────────────────
echo ""
echo -e "${CYAN}=============================================="
echo -e "  STRESS TEST SUMMARY"
echo -e "==============================================${NC}"
echo -e "  Total:  $TOTAL"
echo -e "  ${GREEN}Passed: $PASS${NC}"
echo -e "  ${RED}Failed: $FAIL${NC}"
echo -e "  Report: $REPORT_DIR"
echo -e "${CYAN}==============================================${NC}"

exit $FAIL
