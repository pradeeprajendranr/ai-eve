# install_group2.ps1: writes the CI and tooling files for AI-EVE (step 17, group 2).
# Run from the project folder:
#   powershell -ExecutionPolicy Bypass -File .\install_group2.ps1              (never overwrites)
#   powershell -ExecutionPolicy Bypass -File .\install_group2.ps1 -Overwrite   (replaces, keeps a .old copy)
# Files are written with LF line endings and no BOM.
param([switch]$Overwrite)
$ErrorActionPreference = "Stop"

function Write-File($path, $text) {
    $full = Join-Path (Get-Location) $path
    if (Test-Path $full) {
        if (-not $Overwrite) { Write-Host "SKIPPED (already exists): $path" -ForegroundColor Yellow; return }
        Copy-Item $full "$full.old" -Force
        Write-Host "backed up existing file to $path.old"
    }
    $dir = Split-Path $full -Parent
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force $dir | Out-Null }
    $text = ($text -replace "`r`n", "`n")
    [System.IO.File]::WriteAllText($full, $text, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "wrote $path ($($text.Length) characters)" -ForegroundColor Green
}

Write-File ".github\workflows\ci.yml" @'
# Continuous integration: lint, tests, dependency audit, secret scan, Docker build and smoke test.
# No secrets are needed: the tests use fakes, and nothing here calls GitHub or any paid service.
# Actions are pinned to full commit SHAs (the version is in the comment); Dependabot keeps them current.

name: CI

on:
  push:
    branches: [main]
  pull_request:
  workflow_dispatch:

permissions:
  contents: read

concurrency:
  group: ci-${{ github.ref }}
  cancel-in-progress: true

env:
  PYTHON_VERSION: "3.12"

jobs:
  lint:
    name: Lint (ruff)
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1  # v7.0.1
        with:
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0  # v7.1.0
        with:
          python-version: ${{ env.PYTHON_VERSION }}
      - name: Install ruff (version pinned in requirements-dev.txt)
        run: pip install "$(grep -E '^ruff==' requirements-dev.txt)"
      - run: ruff check .

  test:
    name: Tests (pytest)
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1  # v7.0.1
        with:
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0  # v7.1.0
        with:
          python-version: ${{ env.PYTHON_VERSION }}
          cache: pip
          cache-dependency-path: requirements*.txt
      - run: pip install -r requirements-dev.txt
      - run: python -m pytest -q -p no:cacheprovider

  audit:
    name: Dependency audit (pip-audit)
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1  # v7.0.1
        with:
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0  # v7.1.0
        with:
          python-version: ${{ env.PYTHON_VERSION }}
      - name: Install pip-audit (version pinned in requirements-dev.txt)
        run: pip install "$(grep -E '^pip-audit==' requirements-dev.txt)"
      # Checks exactly the pinned versions in requirements.txt against known vulnerabilities.
      - run: pip-audit -r requirements.txt --no-deps --disable-pip

  secrets:
    name: Secret scan (gitleaks)
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: read
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1  # v7.0.1
        with:
          fetch-depth: 0              # the whole history, not just the latest commit
          persist-credentials: false
      # Free for personal accounts. Organisation accounts need a GITLEAKS_LICENSE secret.
      - uses: gitleaks/gitleaks-action@e0c47f4f8be36e29cdc102c57e68cb5cbf0e8d1e  # v3.0.0
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
          GITLEAKS_CONFIG: .gitleaks.toml

  docker:
    name: Docker build and smoke test
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1  # v7.0.1
        with:
          persist-credentials: false
      - uses: docker/setup-buildx-action@f87e5991a6d7451dcb8d9637bfbc97413f497069  # v4.4.1
      # An empty configuration file is enough to start the services; real values live in your own .env.
      - run: cp .env.example .env
      - name: Run the test suite inside the image
        run: |
          docker build --target test -t ai-eve:test .
          docker run --rm ai-eve:test
      - name: Build and start the services
        run: |
          docker compose build
          docker compose up -d
      - name: Wait until both services are healthy
        run: |
          for service in api dashboard; do
            id="$(docker compose ps -q "$service")"
            for i in $(seq 1 60); do
              status="$(docker inspect --format '{{.State.Health.Status}}' "$id")"
              [ "$status" = "healthy" ] && break
              sleep 3
            done
            echo "$service: $status"
            [ "$status" = "healthy" ] || { docker compose logs "$service" | tail -n 50; exit 1; }
          done
      - name: Health endpoints answer
        run: |
          curl -fsS http://127.0.0.1:8000/health
          curl -fsS http://127.0.0.1:8501/_stcore/health
      - name: No secrets or databases inside the image
        run: |
          docker run --rm --entrypoint sh ai-eve:local -c 'test ! -f /app/.env && ! ls /app/*.db >/dev/null 2>&1'
      - if: always()
        run: docker compose down -v

  postgres:
    name: Migrations on PostgreSQL (optional)
    runs-on: ubuntu-latest
    continue-on-error: true           # reports SQLite-only code; does not fail the build
    services:
      postgres:
        image: postgres:16-alpine
        env:
          POSTGRES_DB: aieve
          POSTGRES_USER: aieve
          POSTGRES_PASSWORD: ci-only-password
        ports:
          - 5432:5432
        options: >-
          --health-cmd "pg_isready -U aieve -d aieve"
          --health-interval 5s --health-timeout 5s --health-retries 10
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1  # v7.0.1
        with:
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0  # v7.1.0
        with:
          python-version: ${{ env.PYTHON_VERSION }}
          cache: pip
          cache-dependency-path: requirements*.txt
      - run: pip install -r requirements.txt -r requirements-postgres.txt
      - run: alembic upgrade head
        env:
          DATABASE_URL: postgresql+psycopg://aieve:ci-only-password@localhost:5432/aieve
'@

Write-File ".github\dependabot.yml" @'
# Weekly pull requests for out-of-date dependencies, Docker base images and GitHub Actions.
version: 2
updates:
  - package-ecosystem: pip
    directory: "/"
    schedule:
      interval: weekly
    groups:
      python-minor-and-patch:
        update-types: ["minor", "patch"]
    open-pull-requests-limit: 5
  - package-ecosystem: docker
    directory: "/"
    schedule:
      interval: weekly
  - package-ecosystem: github-actions
    directory: "/"
    schedule:
      interval: weekly
'@

Write-File "pyproject.toml" @'
# Tool configuration. The project itself is installed from requirements*.txt, not as a package.

[tool.ruff]
target-version = "py312"
line-length = 100
extend-exclude = ["alembic/versions", "evaluation/snapshots", "evaluation/sheets", "demo"]

[tool.ruff.lint]
# Start with real errors only: syntax errors, undefined names, unused imports and variables,
# and the common bug patterns in E7. Tighten later once the codebase is clean.
select = ["E4", "E7", "E9", "F"]
ignore = [
    "E402",   # scripts add the project root to sys.path before importing project modules
]

[tool.ruff.lint.per-file-ignores]
"tests/**" = [
    "E731",   # short throwaway lambdas are fine in tests
    "E702",   # compact "a(); b()" lines are fine in tests
]
'@

Write-File ".pre-commit-config.yaml" @'
# Optional local checks before each commit.  Install once:
#   pip install pre-commit
#   pre-commit install
# Run on everything:  pre-commit run --all-files
repos:
  - repo: https://github.com/pre-commit/pre-commit-hooks
    rev: 3e8a8703264a2f4a69428a0aa4dcb512790b2c8c  # v6.0.0
    hooks:
      - id: trailing-whitespace
      - id: end-of-file-fixer
      - id: check-yaml
      - id: check-merge-conflict
      - id: detect-private-key
      - id: check-added-large-files
        args: ["--maxkb=500"]
  - repo: https://github.com/astral-sh/ruff-pre-commit
    rev: ef6cf06c079dd6b299dfc720b0f14400c9d168e1  # v0.17.5
    hooks:
      - id: ruff
  - repo: https://github.com/gitleaks/gitleaks
    rev: 83d9cd684c87d95d656c1458ef04895a7f1cbd8e  # v8.30.1
    hooks:
      - id: gitleaks
'@

Write-File ".gitattributes" @'
# Line endings: LF in the repository and on checkout, so shell scripts and Docker builds work
# on Windows too. PowerShell scripts keep Windows line endings.
* text=auto eol=lf
*.ps1 text eol=crlf
*.bat text eol=crlf
*.sh text eol=lf

# Binary files
*.png binary
*.jpg binary
*.jpeg binary
*.gif binary
*.pdf binary
*.db binary
'@

Write-File ".editorconfig" @'
root = true

[*]
charset = utf-8
end_of_line = lf
insert_final_newline = true
trim_trailing_whitespace = true
indent_style = space
indent_size = 4

[*.{yml,yaml,json,toml,md}]
indent_size = 2

[*.md]
trim_trailing_whitespace = false

[*.ps1]
end_of_line = crlf

[Makefile]
indent_style = tab
'@

Write-File ".gitleaks.toml" @'
# gitleaks configuration: the default rules plus a small allowlist for documented placeholders.
# Anything that looks like a real secret is still reported.
title = "AI-EVE gitleaks config"

[extend]
useDefault = true

[[allowlists]]
description = "Template and documentation placeholders"
paths = [
  '''(^|/)\.env\.example$''',
]
regexes = [
  '''(?i)(example|dummy|fake|placeholder|not-a-real|changeme)[-_a-z0-9]*''',
]
'@

Write-Host ""
Write-Host "Done. Delete the *.old files once you have checked them."
