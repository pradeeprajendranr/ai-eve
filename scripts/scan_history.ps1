<#
.SYNOPSIS
  Release check 1: look for secrets and personal data in the WHOLE git history.

.DESCRIPTION
  Prints file names, commit ids and counts only. It never prints a secret value.
  Run it from the project folder:
      powershell -ExecutionPolicy Bypass -File .\scripts\scan_history.ps1
  It uses the gitleaks program if it is installed, otherwise Docker, otherwise skips that part
  (the CI workflow runs gitleaks on every push as well).
  Exit code 0 = nothing found, 1 = something to fix, 2 = not run in a git project.
#>
param([string]$Config = ".gitleaks.toml")

$ErrorActionPreference = "Continue"
$Issues = New-Object System.Collections.Generic.List[string]
$Review = New-Object System.Collections.Generic.List[string]

function Step($n, $title) { Write-Host ""; Write-Host "[$n] $title" -ForegroundColor Cyan }
function Pass($msg)   { Write-Host "  OK      $msg" -ForegroundColor Green }
function Found($msg)  { Write-Host "  FOUND   $msg" -ForegroundColor Red; $Issues.Add($msg) | Out-Null }
function Look($msg)   { Write-Host "  REVIEW  $msg" -ForegroundColor Yellow; $Review.Add($msg) | Out-Null }
function Detail($msg) { Write-Host "          $msg" }

if (-not (Test-Path ".git")) { Write-Host "Run this from the project folder (no .git here)."; exit 2 }
$total = (git rev-list --all --count)
Write-Host "Scanning $total commits on all branches and tags."

# ---------------------------------------------------------------- 1. files that must never be committed
Step 1 "File names that ever appeared in the history"
$files = git log --all --name-only --pretty=format: | Where-Object { $_ } | Sort-Object -Unique
$never = @(
    @{ Name = "environment files (.env)";            Regex = '(^|/)\.env(\.(?!example$)[^/]*)?$' },
    @{ Name = "database files or backups";           Regex = '\.(db|sqlite3?)(-journal|-wal|-shm)?$|\.db\.bak|\.bak-' },
    @{ Name = "key material";                        Regex = '\.(pem|p12|pfx)$|(^|/)id_(rsa|ed25519)' },
    @{ Name = "team file with usernames";            Regex = '(^|/)config/teams\.yaml$' },
    @{ Name = "study rating files or snapshots";     Regex = '(^|/)evaluation/(sheets|snapshots)/|(^|/)(key|rater_[A-Za-z0-9]+)\.csv$' }
)
foreach ($rule in $never) {
    $hits = @($files | Where-Object { $_ -match $rule.Regex })
    if ($hits.Count -gt 0) { Found "$($rule.Name): $($hits.Count) file(s) in history"; $hits | Select-Object -First 8 | ForEach-Object { Detail $_ } }
    else { Pass "no $($rule.Name)" }
}
if (@($files | Where-Object { $_ -match '(^|/)CLAUDE\.md$' }).Count -gt 0) {
    Look "CLAUDE.md is in the repository. Read it before making the repository public (notes, paths, names)."
}

# ---------------------------------------------------------------- 2. secret-shaped text anywhere in history
Step 2 "Secret-shaped text in any commit (commit ids only, no values)"
$content = @(
    @{ Name = "GitHub tokens";                 Regex = 'github_pat_[A-Za-z0-9_]{40,}|gh[pousr]_[A-Za-z0-9]{30,}' },
    @{ Name = "pseudonym salt values";         Regex = 'AIEVE_PSEUDONYM_SALT=[A-Za-z0-9_-]{16,}' },
    @{ Name = "API key entries (key:role:identity)"; Regex = 'AIEVE_API_KEYS=(sha256~[0-9a-f]{20,}|[A-Za-z0-9_-]{20,}):(admin|lead|employee):' },
    @{ Name = "private key blocks";            Regex = 'BEGIN (RSA |OPENSSH |EC )?PRIVATE KEY' },
    @{ Name = "cloud access keys";             Regex = 'AKIA[0-9A-Z]{16}' }
)
foreach ($rule in $content) {
    $commits = @(git log --all "-G$($rule.Regex)" --format="%h %ad %s" --date=short)
    if ($commits.Count -gt 0) { Found "$($rule.Name): $($commits.Count) commit(s) touch matching text"; $commits | Select-Object -First 8 | ForEach-Object { Detail $_ } }
    else { Pass "no $($rule.Name)" }
}

# ---------------------------------------------------------------- 3. gitleaks
Step 3 "gitleaks over the whole history (values are redacted)"
$code = $null
$report = Join-Path ([System.IO.Path]::GetTempPath()) "aieve-gitleaks-report.json"
if (Test-Path $report) { Remove-Item $report -Force }
if (Get-Command gitleaks -ErrorAction SilentlyContinue) {
    & gitleaks git . --config $Config --redact --no-banner --report-format json --report-path $report
    $code = $LASTEXITCODE
} elseif (Get-Command docker -ErrorAction SilentlyContinue) {
    $tmp = Split-Path $report -Parent
    & docker run --rm -v "${PWD}:/repo" -v "${tmp}:/out" -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/repo `
        zricethezav/gitleaks:v8.30.1 git /repo --config "/repo/$Config" --redact --no-banner --report-format json --report-path /out/aieve-gitleaks-report.json
    $code = $LASTEXITCODE
} else {
    Look "gitleaks and Docker were not found, so this part was skipped (the CI workflow runs it too)."
}
if ($code -eq 0) { Pass "gitleaks found no leaks" }
elseif ($code -eq 1) {
    Found "gitleaks reported leaks"
    # Only rule, file, line, commit and date are shown. The report also holds an author e-mail and a
    # redacted match; those are never printed, and the report file is deleted afterwards.
    if (Test-Path $report) {
        try {
            $findings = @(Get-Content $report -Raw | ConvertFrom-Json)
            foreach ($f in $findings) {
                $short = ""
                if ($f.Commit) { $short = $f.Commit.Substring(0, [Math]::Min(7, $f.Commit.Length)) }
                Detail ("rule {0}   {1}:{2}   commit {3}   {4}" -f $f.RuleID, $f.File, $f.StartLine, $short, $f.Date)
            }
        } catch { Detail "(could not read the gitleaks report)" }
        Remove-Item $report -Force -ErrorAction SilentlyContinue
    }
}
elseif ($null -ne $code) { Look "gitleaks exited with code $code. If it printed an error, send me that message." }

# ---------------------------------------------------------------- 4. author and committer e-mail addresses
Step 4 "Author and committer e-mail addresses"
$emails = git log --all --format="%ae%n%ce" | Where-Object { $_ } | Sort-Object -Unique
$personal = @($emails | Where-Object { $_ -notmatch '(@users\.noreply\.github\.com|^noreply@github\.com)$' })
if ($personal.Count -eq 0) { Pass "every commit uses a GitHub noreply address" }
else {
    foreach ($e in $personal) {
        $at = $e.IndexOf("@")
        $masked = if ($at -gt 0) { $e.Substring(0, 1) + "***" + $e.Substring($at) } else { "(unusual address)" }
        Look "commits carry a personal address: $masked"
    }
    Detail "Anyone can read these once the repository is public. See the advice in the release notes."
}

# ---------------------------------------------------------------- summary
Write-Host ""
if ($Issues.Count -eq 0 -and $Review.Count -eq 0) { Write-Host "ALL CLEAR" -ForegroundColor Green; exit 0 }
if ($Issues.Count -eq 0) { Write-Host "No secrets found. $($Review.Count) item(s) to review before going public." -ForegroundColor Yellow; exit 0 }
Write-Host "$($Issues.Count) problem(s) to fix before going public:" -ForegroundColor Red
$Issues | ForEach-Object { Write-Host "  - $_" }
exit 1
