# 0007. Database credentials in SSM Parameter Store, one copy per region

- **Status:** accepted
- **Date:** 2026-12-07

## Context

App servers need the database host, user and password at boot. The standby
region must be able to boot servers while the primary region is cut, so it
cannot read anything from the primary. The secret must not be baked into the
AMI or passed in user data, where it would show up in the console.

## Decision

- Terraform generates a 32-character password with `random_password` and
  uses it for the primary database. The replica inherits it.
- Each region's `database` module writes `/bix/drill/db/{host,port,name,user}`
  as `String` parameters and `/bix/drill/db/password` as a `SecureString`
  encrypted with the AWS managed `aws/ssm` key, in its own region.
- At boot, `bix-config.service` reads the parameters from its own region and
  writes `/etc/bix/app.env`, readable only by root and the `bix` user.
- The app connects as the RDS master user, with TLS required.

## Alternatives considered

- **Secrets Manager.** Rotation and cross-region replication built in, but
  USD 0.40 per secret per month, and rotation is not needed for environments
  that live a few hours.
- **RDS-managed master password.** Stored in Secrets Manager in the primary
  region only, so the standby could not read it during an outage without
  extra replication.
- **IAM database authentication.** No stored password, but tokens are
  generated per connection, which adds latency and a failure mode to every
  connection the drill is timing.
- **A separate, less privileged app user.** Better practice, but creating it
  needs SQL access to the database during `terraform apply`, which the
  private database does not allow without a bastion or a Lambda function.

## Consequences

- The password is in the Terraform state. ADR 0004 limits who can read it.
- Each app server's role can read only its region's `/bix/drill/db` path.
- Using the master user means a compromised app server could drop the
  table. For short-lived drill environments with synthetic data, this is
  accepted.
