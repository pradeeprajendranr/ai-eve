# AI-EVE: AI-based Evidence Verification Engine

AI-EVE collects public evidence of work on a task (for example a merged pull request), checks it
with transparent rules, and produces an **explainable score with a confidence value**. Every
number can be traced back to the evidence rows behind it. It is research software, built to study
whether evidence-based scores agree with careful human judgement.

> **Status:** research prototype. The evaluation described in
> [`docs/evaluation_protocol.md`](docs/evaluation_protocol.md) has not produced results yet, so
> nothing here is validated. **Do not use AI-EVE to make decisions about real people.** See
> [What AI-EVE is not](#what-ai-eve-is-not).

## What it does

- **Collects metadata, not content.** Pull requests, reviews, CI checks, issues and due dates from
  GitHub. For chat and meetings (opt-in) only counts, never message text.
- **Verifies with explicit checks.** Timeliness, code signals, documents and screenshots each
  produce a verification value and a confidence. Missing evidence is a visible *gap*, never a zero.
- **Scores with an explanation.** `score = sum(w * c * v) / sum(w * c)` over the evidence types
  that exist, with a confidence for the whole score and a low-evidence flag.
- **Keeps humans in charge.** A lead can override a score or set a deadline; the computed score is
  never overwritten, and every change is written to an audit log with a reason.
- **Protects people.** Salted pseudonyms, hashed API keys with lockout, team scoping, consent
  records, export and erasure, retention limits. See [`docs/privacy.md`](docs/privacy.md).
- **Reports two separate numbers per person** (work quality as a range, and team contribution from
  reviews) instead of one blended rating, plus an experimental engagement block.

## Quick start

You need Docker Desktop, or Python 3.12.

### With Docker (demo, no GitHub token needed)

```powershell
Copy-Item .env.example .env          # then edit .env: see "Configuration" below
docker compose up --build -d
docker compose exec api python scripts/make_demo_data.py
```

Open the dashboard at <http://127.0.0.1:8501> and the API documentation at
<http://127.0.0.1:8000/docs> (change the ports with `AIEVE_API_PORT` / `AIEVE_DASHBOARD_PORT` if
they are taken). In the dashboard, sign in with an API key. The demo is entirely synthetic
(`demo-org/demo-app`, six invented developers) and can be removed with
`python scripts/make_demo_data.py --remove`.

### Without Docker

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
alembic upgrade head
python scripts/make_demo_data.py
python -m uvicorn api.main:app          # API on http://127.0.0.1:8000
streamlit run dashboard/app.py          # dashboard on http://127.0.0.1:8501
```

### With real GitHub data

**Before collecting real data, configure `AIEVE_PSEUDONYM_SALT` in `.env`.** Generate a strong value in PowerShell:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Copy the output into `.env` as `AIEVE_PSEUDONYM_SALT=<generated-value>`. Do this before the first real-data collection: without a salt, legacy IDs use an unsalted hash that can be guessed from public usernames. AI-EVE records the pseudonym scheme and refuses to mix schemes; adding a salt after collecting data requires the documented pseudonym rebuild, which clears collected evidence and scores. Keep the salt private and backed up.

Then put a read-only GitHub token in `.env` (`GITHUB_TOKEN`) and run:

```powershell
python scripts/run_pipeline.py owner/repo --limit 50
```

This collects the most recent issues and pull requests, then scores them. It is the same as running
`scripts/github_sync.py` followed by `scripts/score_all.py`.

## Configuration

Settings come from environment variables (a `.env` file is read automatically). Never commit `.env`.

| Variable | Purpose |
|---|---|
| `AIEVE_API_KEYS` | Comma-separated `key:role:identity` entries. Roles: `admin`, `lead`, `employee`. Store keys hashed (`scripts/hash_keys.py`, values look like `sha256~...`). |
| `AIEVE_PSEUDONYM_SALT` | Secret salt for pseudonymising people. Keep it private; do not change it once data exists. |
| `GITHUB_TOKEN` | Read-only GitHub token, only needed to collect real data. |
| `DATABASE_URL` | Database. Default SQLite (`sqlite:///ai_eve.db`; `/data/ai_eve.db` in Docker). |
| `AIEVE_TEAMS_FILE` | Optional team-scoping file (see [`docs/privacy.md`](docs/privacy.md)). |
| `AIEVE_API_URL` | The dashboard's default API address (Docker sets `http://api:8000`). |
| `AIEVE_API_PORT`, `AIEVE_DASHBOARD_PORT` | Docker host ports (defaults 8000 and 8501). |
| `AIEVE_DATABASE_URL`, `POSTGRES_PASSWORD`, `INSTALL_OCR`, `INSTALL_POSTGRES` | Optional Docker settings; see [`docs/deployment.md`](docs/deployment.md). |

[`.env.example`](.env.example) is a template with no real values.

## How it fits together

```mermaid
flowchart LR
    GH[GitHub public data] --> C[Connectors]
    F[Meeting files, opt-in] --> C
    C --> E[(Evidence store)]
    E --> V[Verifiers]
    V --> S[Scoring engine]
    S --> D[(Scores and audit log)]
    D --> A[API with roles]
    A --> UI[Dashboard]
    E -.-> EV[Evaluation toolkit]
    D -.-> EV
```

More detail: [`docs/architecture.md`](docs/architecture.md),
[`docs/evidence-and-verifiers.md`](docs/evidence-and-verifiers.md),
[`docs/scoring.md`](docs/scoring.md), [`docs/api.md`](docs/api.md).

## What AI-EVE is not

- **Not a performance-management tool.** Activity and review metadata are weak signals of
  contribution. They cannot see mentoring, design thinking, incident response or work that leaves
  no public trace.
- **Not validated.** Until the study in [`docs/evaluation_protocol.md`](docs/evaluation_protocol.md)
  is run and reported, treat every score as a hypothesis.
- **Easy to game in known ways.** For example, approvals from a second account look like real
  approvals to the code verifier, because it sees review states, not who wrote them. The synthetic
  gaming study (`scripts/run_gaming.py`) measures how much such tricks inflate scores.
- **Pseudonymous, not anonymous.** Anyone with the salt can test username guesses against the IDs.

## Repository layout

| Folder | Contents |
|---|---|
| `api/` | FastAPI service: roles, team scoping, export and erasure |
| `dashboard/` | Streamlit dashboard |
| `connectors/` | GitHub collector, conversation (comment) and meeting importers |
| `verifiers/` | Timeliness, code, document and screenshot checks |
| `scoring/` | Scoring engine, pipeline, overrides, person-level report, profiles |
| `privacy/` | Pseudonyms, consent, retention, scheme guard |
| `evaluation/` | Study toolkit: sampler, rating sheets, statistics, analysis, ablation, gaming |
| `db/`, `alembic/`, `schema/` | Database access, migrations, the evidence schema |
| `scripts/` | Command-line tools (collect, score, consent, import, demo data, keys, evaluation) |
| `docs/`, `deploy/`, `docker/` | Documentation, HTTPS example, container entrypoint |
| `tests/` | The test suite |

## Development

```powershell
pip install -r requirements-dev.txt
python -m pytest -q -p no:cacheprovider
ruff check .
```

CI runs lint, tests, a dependency audit, a secret scan and a Docker smoke test on every push. See
[`CONTRIBUTING.md`](CONTRIBUTING.md).

## Cite, license, security

- Cite: see [`CITATION.cff`](CITATION.cff).
- License: Apache-2.0, see [`LICENSE`](LICENSE).
- Security reports: see [`SECURITY.md`](SECURITY.md) (please do not open public issues for them).
- Changes: [`CHANGELOG.md`](CHANGELOG.md).
