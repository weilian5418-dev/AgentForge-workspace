#!/usr/bin/env bash
# Isolated PostgreSQL bootstrap for CI (no business DB, no product credentials).
set -euo pipefail

PGHOST="${PGHOST:-127.0.0.1}"
PGPORT="${PGPORT:-5432}"
PGUSER="${PGUSER:-postgres}"
export PGPASSWORD="${PGPASSWORD:-postgres}"
DB_NAME="${AGENTFORGE_CI_DATABASE:-agentforge_ci}"

psql=(psql -v ON_ERROR_STOP=1 -h "$PGHOST" -p "$PGPORT" -U "$PGUSER")

"${psql[@]}" -d postgres -f deploy/postgres/roles.sql

exists=$("${psql[@]}" -d postgres -Atc "SELECT 1 FROM pg_database WHERE datname = '${DB_NAME}'")
if [[ "$exists" != "1" ]]; then
  "${psql[@]}" -d postgres -c "CREATE DATABASE ${DB_NAME} OWNER agentforge_migrator"
fi

"${psql[@]}" -d postgres <<SQL
GRANT CONNECT ON DATABASE ${DB_NAME} TO agentforge_migrator, agentforge_api, agentforge_driver, agentforge_worker;
GRANT CREATE ON DATABASE ${DB_NAME} TO agentforge_migrator;
ALTER DATABASE ${DB_NAME} OWNER TO agentforge_migrator;
SQL

# grants.sql expects these schemas; migrations create app/queue/index — graph may be absent.
"${psql[@]}" -d "$DB_NAME" <<SQL
CREATE SCHEMA IF NOT EXISTS app AUTHORIZATION agentforge_migrator;
CREATE SCHEMA IF NOT EXISTS queue AUTHORIZATION agentforge_migrator;
CREATE SCHEMA IF NOT EXISTS graph AUTHORIZATION agentforge_migrator;
CREATE SCHEMA IF NOT EXISTS index AUTHORIZATION agentforge_migrator;
SQL

echo "bootstrap complete: database=${DB_NAME}"
