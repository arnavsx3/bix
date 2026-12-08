# Drill environment

Both regions, built for one session and destroyed afterwards. Needs the
bootstrap stack (state bucket and permissions boundary) and a golden AMI
from `images/`.

| Variables | Builds | Cost while running |
|---|---|---|
| `enable_standby=false` | Primary region only (milestone 1) | about USD 0.15 per hour |
| defaults | Both regions and the cross-region replica | about USD 0.30 per hour |
| defaults plus `subdomain=...` | Also TLS, regional names and Route 53 failover | same, plus health checks |

## Build, check, destroy

```bash
export TF_STATE_BUCKET=bix-tfstate-<account-id>
export SESSION=$(date -u +%Y%m%d)-1
terraform init -backend-config="bucket=$TF_STATE_BUCKET"

terraform plan -var session_id=$SESSION -var enable_standby=false -out=drill.tfplan
terraform apply drill.tfplan            # RDS makes this take 10-15 minutes

# Smoke test: a booking round trip through the ALB.
URL=$(terraform output -raw primary_url)
curl -fsS "$URL/readyz"
curl -fsS -X POST "$URL/bookings" -H 'content-type: application/json' \
  -d '{"client_id":"smoke","seq":1}'
curl -fsS "$URL/bookings/smoke/1"

# Destroy with the same variables, then check nothing is left.
terraform destroy -var session_id=$SESSION -var enable_standby=false
for r in us-east-1 us-west-1; do
  aws resourcegroupstaggingapi get-resources --region $r \
    --tag-filters Key=stack,Values=drill --query 'ResourceTagMappingList[].ResourceARN'
done
```

The tagging API can list a deleted resource for a few minutes after it is
gone, so an ARN that appears once may be a stale entry. Check again before
cleaning up by hand.

An AZ can run out of `t4g` capacity. The Auto Scaling group then launches
the server in its other AZ, and `terraform apply` carries on, because the
group ignores failed scaling activities. A failed launch in the activity
history is not an error on its own.
## Experiment 3: boot time

Baked AMI vs configuring at boot ([ADR 0019](../../../../docs/adr/0019-boot-time-experiment.md)).
Both regions run, with no standby servers and automated failover off, so
the script controls the standby group alone. Run from the repository root
after `terraform init`:

```bash
tf() { terraform -chdir=infra/terraform/envs/drill "$@"; }
vars=(-var session_id=$SESSION -var standby_app_count=0 -var auto_failover=false)

tf apply "${vars[@]}" -var standby_boot_mode=baked      # 20-30 minutes, the replica
tf output -json > /tmp/outputs.json
uv run scripts/boot_time.py --outputs /tmp/outputs.json --rounds 5

tf apply "${vars[@]}" -var standby_boot_mode=configure  # changes the launch template
tf output -json > /tmp/outputs.json
uv run scripts/boot_time.py --outputs /tmp/outputs.json --rounds 5

tf destroy "${vars[@]}"
```

Each run writes a report to `reports/drills/`. Commit both, then run
`uv run scripts/summarize.py`.
