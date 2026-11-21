# Deployment

## Docker Compose (recommended)

```powershell
Copy-Item .env.example .env            # edit it: keys, salt, optional token
docker compose config --quiet          # validates the file (prints nothing when fine)
docker compose up --build -d
docker compose ps                      # both services should become (healthy)
```

- **api** (port 8000) and **dashboard** (port 8501) run from one image and are bound to
  `127.0.0.1` only. Change the host ports with `AIEVE_API_PORT` and `AIEVE_DASHBOARD_PORT` in `.env`.
- The database is SQLite in the `aieve-data` volume (`/data/ai_eve.db`). The API container runs
  `alembic upgrade head` on every start, so a new or updated database is migrated automatically.
  Set `AIEVE_SKIP_MIGRATIONS=1` to skip that.
- The dashboard reaches the API at `http://api:8000` through `AIEVE_API_URL`.
- The image holds no secrets: `.env` and any `.db` file are excluded by `.dockerignore`, and
  configuration arrives through the environment.
- **Rebuild after changing code.** The code is copied into the image at build time:
  `docker compose up -d --build`. Changing only `.env` needs `docker compose up -d`.

### Useful commands

```powershell
docker compose exec api python scripts/make_demo_data.py          # synthetic demo
docker compose exec api python scripts/run_pipeline.py owner/repo --limit 50
docker compose logs api --tail 50
docker compose down                    # stop (keeps the data volume)
docker compose down -v                 # stop and DELETE the data volume
```

Run the tests inside the image: `docker build --target test -t ai-eve:test .` then
`docker run --rm ai-eve:test`.

### Backups

SQLite is one file. With the services stopped:

```powershell
docker compose down
docker run --rm -v ai-eve_aieve-data:/data -v ${PWD}:/backup python:3.12-slim cp /data/ai_eve.db /backup/ai_eve.backup.db
```

Keep backups private: they contain pseudonymous personal data. A backup is only useful together
with the salt that built it.

## HTTPS and exposure

Do not publish the plain ports. Put a reverse proxy with HTTPS in front
(`deploy/Caddyfile.example` shows Caddy with automatic certificates, one host name for the API and
one for the dashboard), and keep AI-EVE itself on `127.0.0.1`. Use hashed API keys and the team file
(`docs/privacy.md`).

## Optional: PostgreSQL (untested)

```powershell
# in .env:  POSTGRES_PASSWORD=...  INSTALL_POSTGRES=1
#           AIEVE_DATABASE_URL=postgresql+psycopg://aieve:<password>@postgres:5432/aieve
docker compose --profile postgres up --build -d
```

CI runs the migrations against PostgreSQL as a non-blocking check, but the application itself is
developed and tested on SQLite.

## Optional: OCR

`INSTALL_OCR=1` installs PaddleOCR in the image (a large download). The default image has no OCR and
works without it.

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| `port is already allocated` | Another program uses the port. Set `AIEVE_API_PORT` (or `AIEVE_DASHBOARD_PORT`) in `.env`. |
| `no such host` or `Network is unreachable` during `docker build` | Docker's network or DNS. Restart Docker Desktop (`wsl --shutdown`), try a public DNS (1.1.1.1, 8.8.8.8) or another network. |
| A new script is "not found" in the container | The image is older than the file. Rebuild: `docker compose up -d --build`. |
| `STOP: AIEVE_PSEUDONYM_SALT does not match ...` | The salt changed, was added, or was removed. Restore the original, or rebuild the pseudonyms on purpose (`docs/privacy.md`). |
| `.env` settings seem ignored | Each setting must be on its own line. Check with `python scripts/check_keys.py`. |
| Dashboard shows nothing | The database is empty. Load the demo or collect data. |
