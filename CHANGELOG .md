# Changelog

All notable changes to AI-EVE. The format follows [Keep a Changelog](https://keepachangelog.com/).

## [Unreleased]

## [0.9.0] - 2026-11-23

First complete release candidate. The evaluation study has not been run yet, so no result is claimed.

### Added
- Dependency pins (`requirements*.txt`), Dockerfile and Compose setup, health checks.
- CI (lint, tests, dependency audit, secret scan, Docker smoke test) and Dependabot.
- `scores.confidence` and `scores.low_evidence` columns with a tested migration; readers fall back
  to the explanation text for older rows.
- Demo data (`scripts/make_demo_data.py`), clearly synthetic and excluded from any study sample.
- Project documents: license (Apache-2.0), README and `docs/`, security policy, contributing guide,
  citation file.
- Release checks: `scripts/scan_history.ps1` (secrets and personal data in the whole git history)
  and `scripts/fresh_clone_test.ps1` (clone the committed state and prove it installs, passes its
  tests, migrates, loads the demo and serves the API).

### Changed
- The per-task scoring logic moved into `scoring/pipeline.py` so the evaluation uses the same
  code as the scores (behaviour unchanged, checked by a legacy-equivalence test).
- `opentelemetry-api` pinned to 1.45.2 (a known vulnerability in 1.45.1).

## Earlier work (before the first release)

- Evidence schema, database and migrations; GitHub connector (issues, pull requests, reviews, CI).
- Deadlines (manager-set beats GitHub-derived), code, document and screenshot verifiers, scoring
  engine with explanations and confidence, manager overrides with an audit log.
- API with roles, team scoping, hashed keys with lockout, export and erasure; Streamlit dashboard.
- Person-level report: work quality (with a range) and team contribution, kept as separate numbers.
- Privacy: salted pseudonyms, consent records, metadata-only collection of GitHub comments and
  meeting attendance, retention, scheme guard against mixing pseudonym salts.
- Evaluation toolkit: pre-registration draft, sampler and blind rating sheets, snapshot freezing,
  rating checker, statistics, analysis, ablation, synthetic gaming study.
