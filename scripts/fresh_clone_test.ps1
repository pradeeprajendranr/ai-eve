<#
.SYNOPSIS
  Release check 2: clone ONLY what is committed into a temporary folder and prove it works there.

.DESCRIPTION
  Run it from the project folder:
      powershell -ExecutionPolicy Bypass -File .\scripts\fresh_clone_test.ps1
  Steps: clone, new virtual environment, install requirements-dev.txt, ruff, pytest, database
  migrations on an empty database, synthetic demo data, start the API, call /health, /me and /scores
  with a test key, stop it, clean up. It never reads your .env and never touches your real database
  (it uses a temporary database file and a throw-away salt and key).
  Needs Python 3.12 and internet access (pip downloads the packages).
  Options: -Keep leaves the temporary folder for inspection, -SkipApi skips the API part.
  Exit code 0 = every step passed.
#>
param([switch]$Keep, [switch]$SkipApi)

$ErrorActionPreference = "Stop"
$results = New-Object System.Collections.Generic.List[object]
$dest = Join-Path ([System.IO.Path]::GetTempPath()) ("aieve-fresh-" + (Get-Date -Format "yyyyMMddHHmmss"))
$testKey = "fresh-clone-test-key"
$apiProc = $null
$origin = (Get-Location).Path

function Run-Step($name, [scriptblock]$body) {
    Write-Host ""
    Write-Host ">> $name" -ForegroundColor Cyan
    $clock = [System.Diagnostics.Stopwatch]::StartNew()
    # Output goes to the screen only, so the function returns just PASS or FAIL.
    try { & $body | Out-Host; $status = "PASS"; Write-Host "   PASS" -ForegroundColor Green }
    catch { $status = "FAIL"; Write-Host "   FAIL: $($_.Exception.Message)" -ForegroundColor Red }
    $results.Add([pscustomobject]@{ Step = $name; Result = $status; Seconds = [math]::Round($clock.Elapsed.TotalSeconds, 1) }) | Out-Null
    return ($status -eq "PASS")
}
function Need-Ok($what) { if ($LASTEXITCODE -ne 0) { throw "$what failed (exit code $LASTEXITCODE)" } }

function Find-Python {
    if (($env:OS -eq "Windows_NT") -and (Get-Command py -ErrorAction SilentlyContinue)) { return @("py", "-3.12") }
    foreach ($name in @("python3.12", "python3", "python")) {
        if (Get-Command $name -ErrorAction SilentlyContinue) { return @($name) }
    }
    throw "No Python found. Install Python 3.12."
}

if (-not (Test-Path ".git")) { Write-Host "Run this from the project folder (no .git here)."; exit 2 }
if (git status --porcelain) {
    Write-Host "Note: you have uncommitted changes. This test only sees what is COMMITTED." -ForegroundColor Yellow
}

$py = @(Find-Python)          # @() keeps it a list even when it has one item
$pyArgs = @($py | Select-Object -Skip 1)
$venv = Join-Path $dest ".venv"
$venvPy = $null
$ok = $true

try {
    $ok = (Run-Step "Clone the committed state" {
        git clone --quiet "$origin" "$dest"; Need-Ok "git clone"
        Write-Host "   cloned to $dest"
    }) -and $ok

    if ($ok) {
        Push-Location $dest
        $ok = (Run-Step "Create a virtual environment and install requirements-dev.txt" {
            & $py[0] @pyArgs -m venv $venv; Need-Ok "venv"
            $script:venvPy = if (Test-Path (Join-Path $venv "Scripts\python.exe")) { Join-Path $venv "Scripts\python.exe" } else { Join-Path $venv "bin/python" }
            & $script:venvPy -m pip install --quiet --disable-pip-version-check -r requirements-dev.txt; Need-Ok "pip install"
        }) -and $ok
    }
    if ($ok) {
        # A clean environment: no secrets, a throw-away database, salt and key.
        $env:GITHUB_TOKEN = ""
        $env:DATABASE_URL = "sqlite:///fresh_clone_test.db"
        $env:AIEVE_PSEUDONYM_SALT = "fresh-clone-test-salt-not-a-secret"
        $okLint = Run-Step "ruff check ." { & $venvPy -m ruff check .; Need-Ok "ruff" }
        $okTests = Run-Step "pytest" { & $venvPy -m pytest -q -p no:cacheprovider; Need-Ok "pytest" }
        $ok = $okLint -and $okTests

        if (-not $SkipApi) {
            $okDb = Run-Step "Create the database (alembic upgrade head)" { & $venvPy -m alembic upgrade head; Need-Ok "alembic" }
            $okDemo = $false
            if ($okDb) { $okDemo = Run-Step "Load the synthetic demo data" { & $venvPy scripts/make_demo_data.py; Need-Ok "make_demo_data" } }
            $okApi = $false
            if ($okDemo) {
                $okApi = Run-Step "Start the API, call /health, /me and /scores" {
                    $hash = (& $venvPy -c "from api.security import hash_key; print(hash_key('$testKey'))").Trim()
                    Need-Ok "hash_key"
                    $env:AIEVE_API_KEYS = "${hash}:admin:admin_1"
                    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
                    $listener.Start(); $port = $listener.LocalEndpoint.Port; $listener.Stop()
                    $out = Join-Path $dest "api.out.log"; $err = Join-Path $dest "api.err.log"
                    $script:apiProc = Start-Process -FilePath $venvPy -PassThru -NoNewWindow -RedirectStandardOutput $out -RedirectStandardError $err `
                        -ArgumentList @("-m", "uvicorn", "api.main:app", "--host", "127.0.0.1", "--port", "$port")
                    $base = "http://127.0.0.1:$port"
                    $up = $false
                    for ($i = 0; $i -lt 45 -and -not $up; $i++) {
                        Start-Sleep -Seconds 1
                        try { $up = ((Invoke-RestMethod "$base/health" -TimeoutSec 3).status -eq "ok") } catch { $up = $false }
                    }
                    if (-not $up) { Get-Content $err -Tail 15 | ForEach-Object { Write-Host "   api: $_" }; throw "the API did not become healthy within 45 seconds" }
                    Write-Host "   /health ok"
                    $headers = @{ "X-API-Key" = $testKey }
                    $me = Invoke-RestMethod "$base/me" -Headers $headers
                    if ($me.role -ne "admin") { throw "/me returned role '$($me.role)', expected 'admin'" }
                    Write-Host "   /me ok (role admin)"
                    $scores = @(Invoke-RestMethod "$base/scores" -Headers $headers)
                    if ($scores.Count -lt 1) { throw "/scores returned nothing after loading the demo data" }
                    Write-Host "   /scores ok ($($scores.Count) item(s))"
                    $bad = $null
                    try { Invoke-RestMethod "$base/me" -Headers @{ "X-API-Key" = "wrong-key" } | Out-Null } catch { $bad = $_.Exception.Response.StatusCode.value__ }
                    if ($bad -ne 401) { throw "a wrong key should give 401, got '$bad'" }
                    Write-Host "   wrong key refused (401)"
                }
            }
            $ok = $okDb -and $okDemo -and $okApi -and $ok
        }
    }
}
finally {
    if ($apiProc -and -not $apiProc.HasExited) { Stop-Process -Id $apiProc.Id -Force -ErrorAction SilentlyContinue; Start-Sleep -Seconds 1 }
    Set-Location $origin
    Remove-Item Env:AIEVE_API_KEYS, Env:DATABASE_URL, Env:AIEVE_PSEUDONYM_SALT, Env:GITHUB_TOKEN -ErrorAction SilentlyContinue
    if ($Keep) { Write-Host ""; Write-Host "Kept: $dest" }
    elseif (Test-Path $dest) {
        try { Remove-Item $dest -Recurse -Force -ErrorAction Stop } catch { Write-Host "Could not remove $dest (delete it by hand)." -ForegroundColor Yellow }
    }
}

Write-Host ""
$results | Format-Table -AutoSize | Out-String | Write-Host
if (($results | Where-Object { $_.Result -eq "FAIL" }).Count -eq 0 -and $results.Count -gt 0) { Write-Host "FRESH CLONE WORKS" -ForegroundColor Green; exit 0 }
Write-Host "FRESH CLONE FAILED: see the first FAIL above." -ForegroundColor Red
exit 1