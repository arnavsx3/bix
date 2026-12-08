#!/bin/bash
# Runs once when db-primary is first created: adds the replication user that
# db-standby copies the database with and streams from.
set -euo pipefail
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  -c "CREATE ROLE repl WITH REPLICATION LOGIN PASSWORD 'repl'"
echo "host replication repl all scram-sha-256" >>"$PGDATA/pg_hba.conf"
