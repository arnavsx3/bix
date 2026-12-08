#!/bin/bash
# Starts db-standby as a hot standby of db-primary. On first start it copies
# the primary with pg_basebackup; -R writes standby.signal and the connection
# settings, so Postgres starts as a streaming replica.
set -euo pipefail
if [ ! -s "$PGDATA/PG_VERSION" ]; then
  until pg_basebackup -h db-primary -U repl -D "$PGDATA" -R -X stream; do
    echo "waiting for db-primary" >&2
    rm -rf "${PGDATA:?}"/*
    sleep 1
  done
  chmod 700 "$PGDATA"
fi
exec postgres
