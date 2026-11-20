# Contributing to AI-EVE

Thanks for your interest. AI-EVE is research software, so correctness, privacy and honest
reporting matter more than speed.

## Set up

```powershell
git clone https://github.com/pradeeprajendranr/ai-eve.git
cd ai-eve
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python -m pytest -q -p no:cacheprovider
ruff check .
```

On Linux or macOS use `python3.12 -m venv .venv` and `source .venv/bin/activate`.
Copy `.env.example` to `.env` only if you need to collect real data; the tests and the demo data
need no token and no network.

Optional: `pip install pre-commit && pre-commit install` runs ruff and a secret scan before each commit.

## Try it with demo data

```powershell
alembic upgrade head
python scripts/make_demo_data.py
python -m uvicorn api.main:app
```

Everything in the demo is synthetic.

## Rules for changes

1. **Tests.** Every change comes with tests, and `pytest` and `ruff check .` must pass. CI runs both.
2. **Privacy first.** Never store comment text, message text or meeting content. Never store or
   print a username (use the salted pseudonym). Collection of chat and meeting data is opt-in and
   goes through `privacy/consent.py`.
3. **Synthetic data only in tests and docs.** No real people, tokens or private repositories.
4. **No guessing in the evaluation.** Anything under `evaluation/` follows
   `docs/evaluation_protocol.md`. Do not tune AI-EVE on the study sample, and do not change the
   protocol after it is registered (add an amendment instead).
5. **Small, reviewable commits** with a message that says why.
6. **Migrations.** A change to the database comes with an Alembic migration and a test that runs
   it upgrade, downgrade and upgrade again.

## Reporting problems

Bugs and ideas: open an issue. Security problems: see `SECURITY.md` and do not open a public issue.
