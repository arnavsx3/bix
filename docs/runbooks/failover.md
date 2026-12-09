# Runbook: failing over to the standby region

Use this when the primary region (`us-east-1`) is down and the automated
failover did not finish, or when `auto_failover=false` for a manual test.
Every step uses only `us-west-1` APIs.

Status: both paths were run on 2026-12-09: the manual path (steps 0 to
5) in the milestone 2 test, and the automated path in the milestone 3
test, with no manual step. These were tests, so their times are not
published results.

## 0. Get the names

The URLs come from the Terraform outputs, so the same commands work with
DNS (`https://primary.<subdomain>`) and without it (plain HTTP on the ALB).
Run from `infra/terraform/envs/drill` after `terraform init`.

```bash
PRIMARY=$(terraform output -raw primary_url)
STANDBY=$(terraform output -raw standby_url)
APP=$(terraform output -raw app_url 2>/dev/null || true)   # empty without DNS
SM=$(terraform output -raw failover_state_machine_arn)
```

If the state cannot be read, the names are fixed: database `bix-standby`,
Auto Scaling group `bix-standby-app`, state machine `bix-failover`.

If your own resolver says a name does not exist, it may still hold a
negative answer from before the subdomain was delegated. Ask a public
resolver and pin the address instead:

```bash
ip=$(dig +short app.bix.example.com @1.1.1.1 | head -1)
curl --resolve app.bix.example.com:443:$ip https://app.bix.example.com/readyz
```

## 1. Confirm the primary is down

```bash
curl -sS -m 5 -o /dev/null -w '%{http_code}\n' "$PRIMARY/readyz"
aws cloudwatch describe-alarms --region us-west-1 --alarm-names bix-primary-down \
  --query 'MetricAlarms[0].StateValue' --output text
```

A timeout or `503`, and the alarm in `ALARM`, mean the primary is down. If
only one of them says so, find out why before promoting: promotion cannot be
undone.

## 2. Check what the automated failover already did

```bash
aws stepfunctions list-executions --region us-west-1 --state-machine-arn "$SM" \
  --query 'executions[].{name:name,status:status,start:startDate}' --output table
```

- `RUNNING`: wait; promotion takes several minutes. Writes can work long
  before the execution ends: in the milestone 3 test, bookings succeeded
  about 20 seconds after the workflow started, and the workflow ran for
  another 4 minutes while the instance finished its backup.
- `SUCCEEDED`: skip to step 5.
- `FAILED`, `TIMED_OUT` or none: continue.

## 3. Start the workflow by hand

The workflow is safe to run again; it skips work that is already done.

```bash
aws stepfunctions start-execution --region us-west-1 --state-machine-arn "$SM" \
  --name "manual-$(date -u +%Y%m%dT%H%M%S)"
```

If it fails again, read the failed step in the execution history, then do
step 4 by hand.

## 4. Promote and scale up by hand

```bash
aws rds promote-read-replica --region us-west-1 \
  --db-instance-identifier bix-standby --backup-retention-period 1
aws autoscaling update-auto-scaling-group --region us-west-1 \
  --auto-scaling-group-name bix-standby-app --min-size 2 --desired-capacity 2 --max-size 3
```

`InvalidDBInstanceState` from the first command means a promotion is
already running; carry on. The replica still reads `available` for a short
time after the call, so `aws rds wait db-instance-available` can return
too early. Wait until it is available and has no replication source:

```bash
until aws rds describe-db-instances --region us-west-1 \
    --db-instance-identifier bix-standby \
    --query 'DBInstances[0].[DBInstanceStatus,ReadReplicaSourceDBInstanceIdentifier]' \
    --output text | grep -Eq '^available\s+None$'; do
  sleep 15
done
```

About a minute after promotion, RDS restarts the instance once. Writes
fail for about 30 seconds and then come back by themselves; do not
promote or restart anything because of it.

Writes can work before this loop ends. In the milestone 2 test, RDS
reported the promotion about 70 seconds after the call and a booking
succeeded about 2 minutes after it, while the instance went on through
`modifying` and `backing-up` for another 2 minutes. Run step 5 while you
wait.

## 5. Check the standby serves writes

```bash
curl -fsS "$STANDBY/readyz"
curl -fsS -X POST "${APP:-$STANDBY}/bookings" -H 'content-type: application/json' \
  -d "{\"client_id\":\"runbook\",\"seq\":$(date +%s)}"
curl -sS -o /dev/null -D - "${APP:-$STANDBY}/healthz" | grep -i '^x-bix-region'
```

`/readyz` must return `{"ready":true,"region":"us-west-1"}`, and the
booking must return `200`. The last command shows which region answered
through the failover name. If it still says `us-east-1`, wait for the
60-second TTL and check the Route 53 health check in the console.

## Afterwards

There is no failback (out of scope in `docs/PLAN.md`). Destroy the
environment and build a new one.
