# API

The interactive reference is always available from the running service: **`/docs`** (Swagger) and
**`/redoc`**, for example <http://127.0.0.1:8000/docs>. This page summarises who may call what.

## Authentication

Send your API key in the `X-API-Key` header. Keys have a role (`admin`, `lead`, `employee`) and an
identity, configured in `AIEVE_API_KEYS`.

| Status | Meaning |
|---|---|
| 401 | Key missing or wrong |
| 403 | Your role may not do this, or the person or task is outside your own data or team |
| 404 | Nothing found (no score, no evidence, unknown task) |
| 429 | Too many wrong keys from your address; wait a few minutes |

## Endpoints

| Method and path | Who | What |
|---|---|---|
| `GET /health` | anyone | Liveness check, `{"status": "ok"}` |
| `GET /me` | any key | Your role and identity |
| `GET /scores` | any key | One effective score per task (a manager override beats the computed one). Employees get their own; scoped leads their team's |
| `GET /score?task_id=` | any key | One task's effective score, with an `overridden` flag |
| `GET /evidence?task_id=` | any key | The evidence rows behind a task's score |
| `GET /people/{person_id}/scores` | owner, lead, admin | One person's scores |
| `POST /override` | lead, admin | Replace a score; body `task_id`, `score` (0 to 1), `reason` (5 to 500 characters) |
| `GET /tasks` | lead, admin | All tasks with their manager-set deadlines |
| `GET /deadline?task_id=` | any key | A task's manager-set deadline (employees: only tasks they worked on) |
| `POST /deadline` | lead, admin | Set or move a deadline; body `task_id`, `due_at` (with a time zone), `reason` (3 to 500 characters) |
| `GET /summary/people` | lead, admin | Everyone's person-level report, without the per-task breakdown |
| `GET /people/{person_id}/summary` | owner, lead, admin | One person's report with the breakdown behind each number |
| `GET /people/{person_id}/export` | owner, lead, admin | Everything stored about a person (audited) |
| `DELETE /people/{person_id}` | admin | Erase a person's evidence, scores and identity map (audited) |

"Owner" means the person themselves; a scoped lead is limited to the people on their teams (see
`docs/privacy.md`). The person-level report includes an `engagement` block only when consented chat
or meeting data exists.

## Examples (PowerShell)

Read the key without putting it in your command history:

```powershell
$key = Read-Host "API key"
$h = @{ "X-API-Key" = $key }
$api = "http://127.0.0.1:8000"          # or the port you set in AIEVE_API_PORT

Invoke-RestMethod "$api/me" -Headers $h
Invoke-RestMethod "$api/scores" -Headers $h
```

Task ids contain `#`, which must be written as `%23` in a URL:

```powershell
Invoke-RestMethod "$api/score?task_id=github:demo-org/demo-app%231" -Headers $h
Invoke-RestMethod "$api/evidence?task_id=github:demo-org/demo-app%231" -Headers $h
```

Override a score (lead or admin):

```powershell
$body = @{ task_id = "github:demo-org/demo-app#1"; score = 0.8; reason = "Checked the change by hand" } | ConvertTo-Json
Invoke-RestMethod "$api/override" -Method Post -Headers $h -Body $body -ContentType "application/json"
```

Set a deadline (include a time zone):

```powershell
$body = @{ task_id = "github:demo-org/demo-app#1"; due_at = "2026-12-01T23:59:59+05:30"; reason = "Sprint plan" } | ConvertTo-Json
Invoke-RestMethod "$api/deadline" -Method Post -Headers $h -Body $body -ContentType "application/json"
```

## Versioning

The person-level endpoints return a `version` string (currently `people-v0.1`). Scores carry the
scoring profile version that produced them.
