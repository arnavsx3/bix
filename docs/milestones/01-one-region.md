# Milestone 1: one region

Goal: the booking app runs in `us-east-1` behind an ALB, on a golden AMI,
with its database in RDS. CI checks every change. The environment can be
built and destroyed with one command each.

TLS is deferred to milestone 2. ACM certificates need the domain (open
decision 3), so milestone 1 serves plain HTTP on the ALB's DNS name.

## Build order

Local work comes first because it is free. AWS spend starts at step 5.

| Step | Work | Where it runs | Done when |
|---|---|---|---|
| 1 | Booking API (`app/`): FastAPI, psycopg, sequenced bookings, health and status endpoints, tests | Local, Postgres in Docker | Tests pass in Docker Compose |
| 2 | CI for the app: ruff and pytest against a Postgres service container | GitHub Actions | Workflow green on `main` |
| 3 | Ansible roles (`ansible/`): app install, systemd unit, CloudWatch agent, OS hardening | Local, Amazon Linux 2023 container | Playbook runs clean twice (idempotent) |
| 4 | Terraform modules (`network`, `database`, `compute`) and `envs/drill` with the primary region only | Local `validate` and `tflint` | `terraform validate` and `tflint` pass |
| 5 | Bootstrap stack: state bucket, GitHub OIDC role, USD 45 budget | AWS, applied once from a laptop | Budget visible, role assumable from Actions |
| 6 | Packer template (`images/`): arm64 AMI baked with the Ansible roles, copied to `us-west-1` | AWS, about USD 0.05 per bake | AMI in both regions |
| 7 | First deploy of `envs/drill`, smoke test, destroy | AWS, about USD 0.30 per hour | Booking round trip works through the ALB; destroy leaves no tagged resources |
| 8 | CI for Terraform: `fmt`, `validate`, `tflint`, and `plan` on PRs through OIDC | GitHub Actions | Plan posted on a test PR |

Each step gets its own commits and an ADR for any design choice it makes.
