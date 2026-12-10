#!/usr/bin/env bash
# A drill on one machine, with no AWS: two "regions" in Docker (compose.yaml),
# the load generator, the cut, promotion of the standby database, and the
# audit and report. It checks that the measuring code works end to end
# against the real app and real Postgres replication. The times it prints
# are from Docker, not AWS, and are not results.
#
#   loadgen/e2e/run.sh            # keeps the report in a temporary directory
#   KEEP=1 loadgen/e2e/run.sh     # leaves the containers running afterwards
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
loadgen=$(cd "$here/.." && pwd)
compose=(docker compose -p bix-e2e -f "$here/compose.yaml")
work=$(mktemp -d)
drill_id="e2e-$(date -u +%H%M%S)"
events="$work/events.jsonl"
warmup=${WARMUP:-15}
promote_after=${PROMOTE_AFTER:-5}
hold=${HOLD:-15}
# uv would warn about, and ignore, a virtualenv activated in the caller's shell.
unset VIRTUAL_ENV

loadgen_pid=
cleanup() {
  [ -n "$loadgen_pid" ] && kill -TERM "$loadgen_pid" 2>/dev/null || true
  if [ -z "${KEEP:-}" ]; then
    "${compose[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

echo "== start both regions"
"${compose[@]}" up -d --build --wait --quiet-pull

cd "$loadgen"
uv sync --locked --quiet

echo "== load: $drill_id, ${warmup}s warm-up"
# uv run passes SIGTERM on to the load generator; it does not pass SIGINT.
uv run --locked bix-loadgen run \
  --url http://127.0.0.1:18080 \
  --standby-url http://127.0.0.1:18082 \
  --primary-url http://127.0.0.1:18081 \
  --client-id "$drill_id" --rate 10 --events "$events" &
loadgen_pid=$!
sleep "$warmup"

echo "== cut the primary region"
network=bix-e2e_default
for service in api-primary db-primary; do
  docker network disconnect "$network" "$("${compose[@]}" ps -q "$service")"
done
t0=$(date +%s.%N)

sleep "$promote_after"
echo "== promote the standby database"
"${compose[@]}" exec -T db-standby psql -U bix -d bix -qAt -c "SELECT pg_promote()" >/dev/null

sleep "$hold"
echo "== stop the load"
kill -TERM "$loadgen_pid"
wait "$loadgen_pid" || true
loadgen_pid=

echo "== audit and report"
uv run --locked bix-loadgen report \
  --events "$events" \
  --audit-url http://127.0.0.1:18082 \
  --client-id "$drill_id" --drill-id "$drill_id" \
  --standby-region local-standby --t0 "$t0" \
  --out-dir "$work"

report=$(ls "$work"/*.json)
cat "${report%.json}.md"

# The checks are about the pipeline, not the numbers.
uv run --locked python - "$report" <<'EOF'
import json, sys

r = json.load(open(sys.argv[1]))
rto, aud = r["rto"], r["audit"]
problems = []
if aud["audited_region"] != "local-standby":
    problems.append(f"audit answered by {aud['audited_region']}")
if aud["confirmed"] < 50:
    problems.append(f"only {aud['confirmed']} confirmed bookings")
for key in ("traffic_shift_s", "read_recovery_s", "write_recovery_s"):
    if rto[key] is None:
        problems.append(f"{key} never reached")
if None not in (rto["traffic_shift_s"], rto["write_recovery_s"]) and not (
    rto["traffic_shift_s"] <= rto["write_recovery_s"]
):
    problems.append("traffic shift after write recovery")
rpo = r["rpo"]
if rpo["method"] != "primary_lsn_at_cut":
    problems.append(f"RPO method is {rpo['method']}, not primary_lsn_at_cut")
if rpo["by_method"]["replica_at_cut"] is None:
    problems.append("no replay time at the cut to compare with")
if r["replication"]["primary"]["replica_count"] != 1:
    problems.append("the primary did not report exactly one replica")
# The cut also stops replication here, so nothing the replica lacked at the
# cut can turn up after failover.
if rpo["missing_after_failover"] > rpo["missing_at_cut"]:
    problems.append("the audit found more missing than the check at the cut")
if problems:
    sys.exit("FAIL: " + "; ".join(problems))
print("PASS")
EOF
