# ============================================================
#  MASTER STRESS TEST RUNNER (PowerShell)
#  Runs ALL stress tests across every service.
# ============================================================

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$ReportDir = "$ScriptDir\test_reports\$Timestamp"
$PASS = 0
$FAIL = 0
$null = New-Item -ItemType Directory -Path $ReportDir -Force

function Header($text) {
    Write-Host "`n==============================================" -ForegroundColor Cyan
    Write-Host "  $text" -ForegroundColor Cyan
    Write-Host "==============================================" -ForegroundColor Cyan
}

function Run-Test($name, $scriptBlock) {
    Write-Host "`n  >>> $name" -ForegroundColor Yellow
    $logFile = "$ReportDir\$($name.Replace('/','_').Replace(':','_')).log"
    try {
        $output = & $scriptBlock 2>&1 | Out-String
        $output | Out-File -FilePath $logFile -Encoding utf8
        if ($LASTEXITCODE -eq 0 -or -not $LASTEXITCODE) {
            Write-Host "  [PASS] $name" -ForegroundColor Green
            $script:PASS++
        } else {
            Write-Host "  [FAIL] $name (exit code: $LASTEXITCODE)" -ForegroundColor Red
            $script:FAIL++
        }
    } catch {
        Write-Host "  [FAIL] $name`: $_" -ForegroundColor Red
        $script:FAIL++
    }
}

# ─── Preparation ─────────────────────────────────────────
Header "PREPARATION: Stopping Application Containers"
Write-Host "Stopping application containers to avoid race conditions with local stress tests..."
docker stop pipeline-job-submission pipeline-outbox-publisher pipeline-job-worker

Header "PREPARATION: Building Frontends"
Push-Location "$ScriptDir\frontend\web-client"
npm install
npm run build
Pop-Location
Push-Location "$ScriptDir\frontend\replay-interface"
npm install
npm run build
Pop-Location

# ─── Service: job-submission-service ───────────────────
Header "STRESS: job-submission-service (Jest)"
Run-Test "job-submission: API stress" {
    Push-Location "$ScriptDir\services\job-submission-service"
    npx jest tests/stress/api_stress.test.js --forceExit --verbose 2>&1
    Pop-Location
}
Run-Test "job-submission: Job service stress" {
    Push-Location "$ScriptDir\services\job-submission-service"
    npx jest tests/stress/job_service_stress.test.js --forceExit --verbose 2>&1
    Pop-Location
}

# ─── Service: outbox-publisher ─────────────────────────
Header "STRESS: outbox-publisher (Jest)"
Run-Test "outbox-publisher: Publisher stress" {
    Push-Location "$ScriptDir\services\outbox-publisher"
    npx jest tests/stress/publisher_stress.test.js --forceExit --verbose 2>&1
    Pop-Location
}
Run-Test "outbox-publisher: Connection stress" {
    Push-Location "$ScriptDir\services\outbox-publisher"
    npx jest tests/stress/connection_stress.test.js --forceExit --verbose 2>&1
    Pop-Location
}

# ─── Service: job-worker ───────────────────────────────
Header "STRESS: job-worker (pytest)"
Write-Host "Ensuring pytest is installed for job-worker..."
Push-Location "$ScriptDir\services\job-worker"
& ".\venv\Scripts\python.exe" -m pip install pytest pytest-asyncio
$env:PYTHONPATH = "src"
Run-Test "job-worker: Consumer stress" {
    & ".\venv\Scripts\python.exe" -m pytest tests/stress/test_consumer_stress.py -v --tb=short 2>&1
}
Run-Test "job-worker: Workflow stress" {
    & ".\venv\Scripts\python.exe" -m pytest tests/stress/test_workflow_stress.py -v --tb=short 2>&1
}
Run-Test "job-worker: Circuit breaker stress" {
    & ".\venv\Scripts\python.exe" -m pytest tests/stress/test_circuit_breaker_stress.py -v --tb=short 2>&1
}
Run-Test "job-worker: Heartbeat stress" {
    & ".\venv\Scripts\python.exe" -m pytest tests/stress/test_heartbeat_stress.py -v --tb=short 2>&1
}
$env:PYTHONPATH = ""
Pop-Location

# ─── Integration Tests (Isolated) ─────────────────────
Header "STRESS: Integration (Isolated)"
Run-Test "integration: PostgreSQL stress" {
    & "python" "$ScriptDir\tests\integration\test_postgres_stress.py" 2>&1
}

# ─── Start Application Containers for Full Integration ─
Header "PREPARATION: Starting Application Containers"
Write-Host "Starting application containers for full pipeline integration tests..."
docker start pipeline-job-submission pipeline-outbox-publisher pipeline-job-worker
Start-Sleep -Seconds 15

# ─── Integration Tests (Live) ─────────────────────────
Header "STRESS: Integration (Live)"
Run-Test "integration: Full pipeline" {
    & "python" "$ScriptDir\tests\integration\test_full_pipeline.py" 2>&1
}
Run-Test "integration: RabbitMQ topology stress" {
    & "python" "$ScriptDir\tests\integration\test_rabbitmq_stress.py" 2>&1
}

# ─── Visualization Tests ──────────────────────────────
Header "STRESS: Visualization"
Run-Test "viz: Graph + layout + renderer" {
    & "python" -m pytest "$ScriptDir\tests\perf\test_visualization_stress.py" -v --tb=short 2>&1
}

# ─── Frontend Build Tests ──────────────────────────────
Header "STRESS: Frontend builds"
Run-Test "frontend: Build verification" {
    & "powershell" "-File" "$ScriptDir\tests\frontend\test_build_stress.ps1" 2>&1
}

# ─── Performance Benchmark ──────────────────────────────
Header "PERFORMANCE BENCHMARK"
Run-Test "perf: Pipeline benchmark" {
    $env:BENCHMARK_OUTPUT = "$ReportDir\benchmark_results.json"
    & "python" "$ScriptDir\tests\perf\benchmark_pipeline.py" 2>&1
}

# ─── Summary ────────────────────────────────────────────
$Total = $PASS + $FAIL
Write-Host "`n==============================================" -ForegroundColor Cyan
Write-Host "  STRESS TEST SUMMARY" -ForegroundColor Cyan
Write-Host "==============================================" -ForegroundColor Cyan
Write-Host "  Total:  $Total"
Write-Host "  Passed: $PASS" -ForegroundColor Green
Write-Host "  Failed: $FAIL" -ForegroundColor Red
Write-Host "  Report: $ReportDir"
Write-Host "==============================================" -ForegroundColor Cyan

exit $FAIL
