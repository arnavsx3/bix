# Runbook: cleaning up after a drill

Use this when the game-day `destroy` job failed, the nightly cleanup
reported leftovers, or a budget alert arrived. Status: draft until it has
been used once.

## 1. See what is left

```bash
uv run scripts/cleanup.py leftovers
```

Each line is a region, an ARN and the session that created it. An ARN that
was deleted in the last few minutes can still appear; run it again after 10
minutes before acting on it.

## 2. Destroy with Terraform first

Terraform knows the dependencies, so it deletes things in the right order.

```bash
cd infra/terraform/envs/drill
terraform init -backend-config="bucket=$TF_STATE_BUCKET"
terraform state list | wc -l
terraform destroy -var session_id=cleanup -var subdomain="$BIX_SUBDOMAIN"
```

Common failures:

| Error | Cause | Fix |
|---|---|---|
| `DependencyViolation` on a VPC or subnet | Network interfaces of a deleted load balancer or Lambda are still being removed | Wait 5 minutes and run destroy again |
| `InvalidDBInstanceState` | The replica is being promoted | Wait until it is `available`, then run destroy again |
| `Error acquiring the state lock` | Another run holds the lock, or one crashed | Check that no workflow is running, then `terraform force-unlock <ID>` |
| Network ACL in use | Subnets still on the fault ACL | Destroy again; subnets are deleted before the ACL |

## 3. Delete what Terraform no longer tracks

Only for ARNs that are still listed after a successful destroy. Delete them
in the console or with the CLI, by session tag, in this order: Auto Scaling
groups, load balancers, RDS instances, NAT gateways, Elastic IPs, VPCs.

## 4. Old AMIs and snapshots

```bash
uv run scripts/cleanup.py prune-amis --keep 2 --dry-run
uv run scripts/cleanup.py prune-amis --keep 2
```

## 5. Check the spend

```bash
aws ce get-cost-and-usage --time-period Start=$(date -u +%Y-%m-01),End=$(date -u -d tomorrow +%F) \
  --granularity MONTHLY --metrics UnblendedCost \
  --filter '{"Not":{"Dimensions":{"Key":"RECORD_TYPE","Values":["Credit"]}}}'
```

Compare the result with the USD 45 ceiling in `docs/PLAN.md`. Each Cost
Explorer API call costs USD 0.01, so do not run it in a loop.
