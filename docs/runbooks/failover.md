# Runbook: failing over to the standby region

Use this when the primary region (`us-east-1`) is down and the automated
failover did not finish, or when `auto_failover=false` for a manual test.
Every step uses only `us-west-1` APIs.

Status: draft. The commands are written against the Terraform in
`infra/terraform/envs/drill` and are checked in the milestone 2 and 3 tests.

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

- `RUNNING`: wait; promotion takes several minutes.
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
