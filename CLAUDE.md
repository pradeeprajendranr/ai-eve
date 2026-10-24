# AI-EVE (AI Evidence Verification Engine)

A framework that collects work evidence (Git/PRs, task deadlines, documents), verifies it, and produces an explainable work-contribution score per person per task.

## Rules

- Use Python, FastAPI, Pydantic, SQLAlchemy with Alembic, PyGithub, and pytest. Use SQLite for now.
- The developer uses Windows PowerShell. Give commands in PowerShell syntax.
- Connectors only collect and normalize data. They never score.
- Verifiers return `(verification 0-1, confidence 0-1, explanation)`.
- Task score = `sum(w*c*v) / sum(w*c)`. Weights live in YAML profiles and are never hardcoded.
- Missing evidence is flagged as an evidence gap, not scored as zero.
- Privacy: use pseudonymous `person_id` only. Do not put real names or email addresses in the evidence table. Never commit tokens or `.env` files. Store metadata, not full source code.
- Every score must carry an explanation. Every manager override must be written to `audit_log`.
- Write a pytest for every new function. Keep code simple and commented.
- Work one step at a time and wait for the user's approval before moving on.
