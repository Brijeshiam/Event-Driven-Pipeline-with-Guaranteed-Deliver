#!/bin/bash
# Frontend build stress tests
# Tests that both frontends build successfully and the output is valid

set -e

echo "=============================================="
echo "  FRONTEND BUILD STRESS TESTS"
echo "=============================================="

PASS=0
FAIL=0

check() {
    local name="$1"
    local cmd="$2"
    echo ""
    echo "--- $name ---"
    if eval "$cmd" 2>&1; then
        echo "  [PASS] $name"
        PASS=$((PASS + 1))
    else
        echo "  [FAIL] $name"
        FAIL=$((FAIL + 1))
    fi
}

# Web Client
check "web-client: npm install" \
    "cd frontend/web-client && npm ci --prefer-offline 2>&1 | tail -5"

check "web-client: vite build" \
    "cd frontend/web-client && npm run build 2>&1 | tail -10"

check "web-client: dist exists" \
    "test -f frontend/web-client/dist/index.html && test -f frontend/web-client/dist/assets/index-*.css"

check "web-client: dist has CSS and JS" \
    "ls frontend/web-client/dist/assets/ | grep -q '.css' && ls frontend/web-client/dist/assets/ | grep -q '.js'"

# Replay Interface
check "replay-interface: npm install" \
    "cd frontend/replay-interface && npm ci --prefer-offline 2>&1 | tail -5"

check "replay-interface: vite build" \
    "cd frontend/replay-interface && npm run build 2>&1 | tail -10"

check "replay-interface: dist exists" \
    "test -f frontend/replay-interface/dist/index.html"

echo ""
echo "=============================================="
echo "  RESULTS: $PASS passed, $FAIL failed"
echo "=============================================="

exit $FAIL
