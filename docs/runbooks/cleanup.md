# Runbook: cleaning up after a drill

Use this when the game-day `destroy` job failed, the nightly cleanup
reported leftovers, or a budget alert arrived. Status: draft until it has
been used once.

## 1. See what is left

```bash
uv run scripts/cleanup.py leftovers
```

Each line is a region, an ARN and the session that created it. The tagging
API keeps listing deleted resources for a while, so the script checks each
EC2 and RDS entry with a describe call and drops those that are gone. Other
resource types are listed as the tagging API reports them; check those in
the console before deleting anything.

## 2. Destroy with Terraform first

Terraform knows the dependencies, so it deletes things in the right order.

```bash
cd infra/terraform/envs/drill
terraform init -backend-config="bucket=$TF_STATE_BUCKET"
terraform state list | wc -l
terraform destroy -var session_id=cleanup -var subdomain="$BIX_SUBDOMAIN"
```

Destroy deletes what is in the state, so the other variables do not need to
match the build. A milestone 1 environment (`enable_standby=false`) or an
experiment 3 one (`standby_boot_mode=configure`) is destroyed by the same
command. Leave `subdomain` empty if the bootstrap stack has no hosted zone.

Common failures:

| Error | Cause | Fix |
|---|---|---|
| `DependencyViolation` on a VPC or subnet | Network interfaces of a deleted load balancer or NAT gateway are still being removed | Wait 5 minutes and run destroy again |
| `InvalidDBInstanceState` | The replica is being promoted | Wait until it is `available`, then run destroy again |
| `Error acquiring the state lock` | Another run holds the lock, or one crashed | Check that no workflow is running, then `terraform force-unlock <ID>` |
| Network ACL in use | Subnets still on the fault ACL | Destroy again; subnets are deleted before the ACL |

## 3. Delete what Terraform no longer tracks

Only for ARNs that are still listed after a successful destroy. Delete them
in the console or with the CLI, by session tag, in this order:

1. Auto Scaling groups, then launch templates
2. Load balancers and target groups
3. RDS instances (the replica before the primary), then DB subnet and
   parameter groups
4. NAT gateways, then Elastic IPs
5. Lambda function, Step Functions state machine, EventBridge rule and
   schedule, CloudWatch alarms, dashboard and log groups, SSM parameters,
   SNS topic
6. Security groups, subnets, route tables, network ACLs, internet gateways,
   VPCs

IAM is global, so leftover workload roles may not show up in the regional
list. Check for them separately; the `bix-github-*` roles belong to the
bootstrap stack and stay:

```bash
aws iam list-roles --query \
  "Roles[?starts_with(RoleName, 'bix-') && !starts_with(RoleName, 'bix-github-')].RoleName"
aws iam list-instance-profiles --query \
  "InstanceProfiles[?starts_with(InstanceProfileName, 'bix-')].InstanceProfileName"
```

## 4. Old AMIs and snapshots

```bash
uv run scripts/cleanup.py prune-amis --keep 2 --dry-run
uv run scripts/cleanup.py prune-amis --keep 2
```

## 5. Check the spend

```bash
aws ce get-cost-and-usage --region us-east-1 --time-period Start=$(date -u +%Y-%m-01),End=$(date -u -d tomorrow +%F) \
  --granularity MONTHLY --metrics UnblendedCost \
  --filter '{"Not":{"Dimensions":{"Key":"RECORD_TYPE","Values":["Credit"]}}}'
```

Compare the result with the USD 45 ceiling in `docs/PLAN.md`. Each Cost
Explorer API call costs USD 0.01, so do not run it in a loop.
