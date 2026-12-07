# Runbook: failing over to the standby region

Use this when the primary region (`us-east-1`) is down and the automated
failover did not finish, or when `auto_failover=false` for a manual test.
Every step uses only `us-west-1` APIs.

Status: draft. The commands are written against the Terraform in
`infra/terraform/envs/drill` and are checked in the milestone 2 and 3 tests.

## 1. Confirm the primary is down

```bash
curl -sS -m 5 -o /dev/null -w '%{http_code}\n' https://primary.<subdomain>/readyz
aws cloudwatch describe-alarms --region us-west-1 --alarm-names bix-primary-down \
  --query 'MetricAlarms[0].StateValue'
```

A timeout or `503`, and the alarm in `ALARM`, mean the primary is down. If
only one of them says so, find out why before promoting: promotion cannot be
undone.

## 2. Check what the automated failover already did

```bash
SM=$(aws stepfunctions list-state-machines --region us-west-1 \
  --query "stateMachines[?name=='bix-failover'].stateMachineArn" --output text)
aws stepfunctions list-executions --region us-west-1 --state-machine-arn "$SM" \
  --query 'executions[].{status:status,start:startDate}' --output table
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
aws rds wait db-instance-available --region us-west-1 --db-instance-identifier bix-standby
```

## 5. Check the standby serves writes

```bash
curl -fsS https://standby.<subdomain>/readyz
curl -fsS -X POST https://app.<subdomain>/bookings -H 'content-type: application/json' \
  -d "{\"client_id\":\"runbook\",\"seq\":$(date +%s)}"
dig +short app.<subdomain>
```

`/readyz` must return `{"ready":true,"region":"us-west-1"}`. If `app` still
resolves to the primary, wait for the 60-second TTL and check the Route 53
health check in the console.

## Afterwards

There is no failback (out of scope in `docs/PLAN.md`). Destroy the
environment and build a new one.
