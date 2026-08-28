# Frontend build stress tests (PowerShell)
$PASS = 0
$FAIL = 0

Write-Host "=============================================="
Write-Host "  FRONTEND BUILD STRESS TESTS"
Write-Host "=============================================="

function Check-Test {
    param($Name, $ScriptBlock)
    Write-Host "`n--- $Name ---"
    try {
        & $ScriptBlock
        Write-Host "  [PASS] $Name"
        $script:PASS++
    } catch {
        Write-Host "  [FAIL] $Name`: $_"
        $script:FAIL++
    }
}

Push-Location "$PSScriptRoot\..\.."

# Web Client
Check-Test "web-client: dist exists" {
    if (-not (Test-Path "frontend/web-client/dist/index.html")) {
        throw "index.html not found"
    }
}

Check-Test "web-client: dist has CSS" {
    $cssFiles = Get-ChildItem "frontend/web-client/dist/assets/*.css"
    if ($cssFiles.Count -eq 0) { throw "No CSS files" }
}

Check-Test "web-client: dist has JS" {
    $jsFiles = Get-ChildItem "frontend/web-client/dist/assets/*.js"
    if ($jsFiles.Count -eq 0) { throw "No JS files" }
}

Check-Test "web-client: HTML references assets" {
    $html = Get-Content "frontend/web-client/dist/index.html" -Raw
    if (-not ($html -match 'src="\.?\/assets\/index-')) { throw "No JS ref in HTML" }
    if (-not ($html -match 'href="\.?\/assets\/index-')) { throw "No CSS ref in HTML" }
}

# Replay Interface
Check-Test "replay-interface: dist exists" {
    if (-not (Test-Path "frontend/replay-interface/dist/index.html")) {
        throw "index.html not found"
    }
}

Check-Test "replay-interface: HTML valid" {
    $html = Get-Content "frontend/replay-interface/dist/index.html" -Raw
    if (-not ($html -match '<div id="root"></div>')) { throw "Missing root div" }
    if (-not ($html -match 'src="\.?\/assets\/index-')) { throw "No JS ref" }
}

# package.json verification
Check-Test "web-client: package.json valid" {
    $pkg = Get-Content "frontend/web-client/package.json" -Raw | ConvertFrom-Json
    if (-not $pkg.dependencies.react) { throw "React dependency missing" }
}

Check-Test "replay-interface: package.json valid" {
    $pkg = Get-Content "frontend/replay-interface/package.json" -Raw | ConvertFrom-Json
    if (-not $pkg.dependencies.react) { throw "React dependency missing" }
}

Pop-Location

Write-Host "`n=============================================="
Write-Host "  RESULTS: $PASS passed, $FAIL failed"
Write-Host "=============================================="

exit $FAIL
