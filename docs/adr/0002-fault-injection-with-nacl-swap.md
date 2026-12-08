# 0002. Cut the primary region with a network ACL swap instead of AWS FIS

- **Status:** accepted
- **Date:** 2026-12-07

## Context

The plan used AWS Fault Injection Service (FIS) to cut the primary region's
network. The account is on the AWS Free plan, and every FIS call fails with
`SubscriptionRequiredException`. FIS needs the Paid plan.

FIS's `aws:network:disrupt-connectivity` action works by replacing the network
ACL on the target subnets with one that denies all traffic, then restoring the
original ACL afterwards
([AWS docs](https://docs.aws.amazon.com/fis/latest/userguide/fis-actions-reference.html#network-actions-reference)).

## Decision

Do the same thing without FIS:

- Terraform creates a deny-all network ACL in the primary VPC. It starts with
  no subnets associated.
- The game day script records the current ACL association of every primary
  subnet, then calls `ec2:ReplaceNetworkAclAssociation` to move each subnet to
  the deny-all ACL. The calls run in parallel. In the first test on AWS
  they ran one after another, and the last successful booking was sent
  about 2.4 seconds before `T0`, so the first subnets were cut well before
  `T0`. The time just after the last call returns is the
  failure time `T0` in the drill report, which also records how long the
  cut took.
- The script never restores the original ACLs during a drill. The environment
  is destroyed afterwards. Because Terraform owns the deny-all ACL, `terraform
  destroy` removes it with the VPC.

## Alternatives considered

- **Upgrade to the Paid plan and use FIS.** This is the managed, more credible
  option, and it adds about USD 0.50 per drill. On the Paid plan, charges
  beyond the credits are billed, and the account no longer closes
  automatically when credits run out. This is the account owner's decision.
  If the account is upgraded, this ADR can be superseded with little rework,
  because FIS does the same ACL swap.
- **Stop the primary database or app servers.** That simulates a server
  failure, not a region failure. RDS also refuses to stop a primary that has
  a read replica.
- **Remove the primary from Route 53 by hand.** This skips detection, which is
  one of the phases being measured.

## Consequences

- Free, and works on the current account.
- The fault is the same mechanism FIS uses, so the measured RTO is comparable.
- The script needs `ec2:ReplaceNetworkAclAssociation` and
  `ec2:DescribeNetworkAcls` on the primary VPC only. That is added to the
  GitHub OIDC role, scoped by the `project=bix` tag where IAM allows it.
- Network ACLs act at the subnet boundary, so traffic between two resources
  in the same subnet is not blocked. App servers and the database are in
  different subnets, so the app loses its database as well as its users.
- Whether an ACL swap stops RDS cross-region replication is still unknown
  (open decision 2 in `docs/PLAN.md`). It has to be tested before any RPO
  number is published.
