#!/bin/sh
# Create or upgrade the database schema, then start the given command.
# Only the API container needs migrations; the dashboard talks to the API.
set -e
if [ "${AIEVE_SKIP_MIGRATIONS:-0}" != "1" ]; then
    alembic upgrade head
fi
exec "$@"