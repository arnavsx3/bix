# Bootstrap stack

Long-lived resources: the Terraform state bucket (`us-west-1`), the GitHub
Actions roles, the IAM permissions boundary, the USD 45 budget, and the
`bix-alarms` SNS topic that drill alarms notify. See ADRs 0004, 0008 and
0023.

AWS emails each address in `alarm_emails` a confirmation link after the
first apply. Click it once; alarms from every drill then arrive.

Everything is tagged `project=bix`, `stack=bootstrap`. The stack costs
nothing while idle, apart from a few cents of S3 storage.

## First apply

The state bucket does not exist yet, so the first apply uses local state and
then moves it into the bucket. Run from this directory with administrator
credentials.

```bash
# 1. Use local state for the first apply. *_override.tf is gitignored.
printf 'terraform {\n  backend "local" {}\n}\n' > backend_override.tf
terraform init
terraform plan -out=bootstrap.tfplan
terraform apply bootstrap.tfplan

# 2. Move the state into the new bucket.
export TF_STATE_BUCKET=$(terraform output -raw state_bucket)
rm backend_override.tf bootstrap.tfplan
terraform init -migrate-state -force-copy -backend-config="bucket=$TF_STATE_BUCKET"
terraform plan                       # must show no changes
rm terraform.tfstate terraform.tfstate.backup

# 3. Tell GitHub Actions about the roles and the bucket.
gh variable set TF_STATE_BUCKET    --body "$TF_STATE_BUCKET"
gh variable set AWS_PLAN_ROLE_ARN  --body "$(terraform output -raw plan_role_arn)"
gh variable set AWS_DEPLOY_ROLE_ARN --body "$(terraform output -raw deploy_role_arn)"
```

## Delegating the subdomain (milestone 2)

Once the subdomain is chosen (ADR 0013), apply with it, then add the printed
name servers as four NS records for the subdomain at the parent domain's DNS
provider:

```bash
terraform plan -var subdomain=bix.example.com -out=bootstrap.tfplan
terraform apply bootstrap.tfplan
terraform output name_servers
dig +short NS bix.example.com    # must list the same name servers
```

## Later changes

```bash
terraform init -backend-config="bucket=$TF_STATE_BUCKET"
terraform plan -out=bootstrap.tfplan
terraform apply bootstrap.tfplan
```

## Tearing the project down

Destroy the drill environment first. Then apply with
`-var allow_state_bucket_destroy=true`, so the bucket can be emptied, and run
`terraform destroy`. The state of the destroy itself is lost with the
bucket, which is expected at that point.
