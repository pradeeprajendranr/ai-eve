# Architecture

## Data flow

1. **Collect.** `connectors/github_connector.py` reads issues, pull requests, reviews and CI check
   runs through the GitHub API and turns each into an **evidence row**. Optional connectors read
   comment metadata (`connectors/conversation.py`) and meeting attendance files
   (`connectors/meeting_import.py`). All of them go through `privacy/` first: people become salted
   pseudonyms, and chat or meeting data is only read for people who gave consent.
2. **Store.** Evidence goes into the `evidence` table through `scripts/github_sync.py`
   (`save_collection`). Tasks, people and an audit log are in the same database.
3. **Verify.** `scoring/pipeline.py` groups evidence by task and runs each verifier in `verifiers/`.
4. **Score.** `scoring/engine.py` combines the verifier results using the weights in the scoring
   profile (`scoring/profiles/developer.yaml`) and returns a score, a confidence, a low-evidence
   flag and a plain-language explanation.
5. **Save.** `scoring/store.py` writes computed scores and manager overrides (separate rows) and the
   audit log.
6. **Serve.** `api/main.py` exposes scores, evidence and reports with role and team checks.
   `dashboard/app.py` is a client of the API and has no database access.

`scripts/run_pipeline.py` runs steps 1 to 5 for one repository.

## Main tables

| Table | Holds |
|---|---|
| `evidence` | One row per fact (id, pseudonymous person, task, type, source, timestamp, payload) |
| `tasks` | Task ids, titles and manager-set deadlines |
| `scores` | Computed scores and manager overrides (own rows), with `confidence` and `low_evidence` |
| `people`, `person_identity_map` | Pseudonymous people |
| `consent` | Opt-in records for chat and meeting data (person, source, scope, granted, revoked) |
| `audit_log` | Who changed what and why (overrides, deadlines, consent, exports, erasures) |

The schema is managed with Alembic migrations (`alembic/versions/`). The container runs
`alembic upgrade head` on start.

## Design rules

- **Evidence first.** A score is always reproducible from stored evidence by the pipeline.
- **Gaps are not zeros.** Missing evidence lowers the confidence, not the score.
- **Humans can override, never silently.** An override is its own row, with a reason and an actor.
- **Metadata only.** Comment, message and meeting content is never stored.
- **One code path.** The evaluation re-scores through `scoring/pipeline.py`, the same code that
  produced the stored scores.

## Extending it

- **A new evidence type:** add a connector that emits evidence rows, a verifier in `verifiers/`
  that returns `(verification, confidence, note)`, add it to `scoring/pipeline.py`, and give it a
  weight in the profile. Add tests, and a migration if the schema changes.
- **A new profile** (another kind of work): a new YAML file in `scoring/profiles/`.
