# 0019. Experiment 3: baked AMI vs configuring at boot

- **Status:** accepted
- **Date:** 2026-12-09

## Context

Experiment 3 asks how much the golden AMI (ADR 0009) saves when a
pilot-light standby has to start its first server. The milestone 5 plan
calls for five scale-ups with the golden AMI and five with a plain Amazon
Linux 2023 AMI whose user data runs the same Ansible roles. It does not
need a full drill.

## Decision

- **Same code in both modes.** The compute module has a `boot_mode`
  variable. `baked` uses the golden AMI. `configure` uses the newest
  Amazon Linux 2023 arm64 AMI from the public SSM parameter, and its user
  data runs `configure-at-boot.sh.tftpl`: install git, Python and uv (same
  version and SHA256 as the app role), install ansible-core 2.22 with uv,
  clone this repository at the golden AMI's `git_sha` tag, run
  `playbooks/golden-ami.yml` against the server itself, and start the
  services. Only the standby uses it, through `standby_boot_mode` in
  `envs/drill`.
- **Grace period.** In `configure` mode the Auto Scaling health check grace
  period is 900 seconds instead of 90, so the group does not replace a
  server that is still configuring itself.
- **Measurement.** `scripts/boot_time.py` reads the Terraform outputs,
  checks that the standby group is at 0, then for each round calls
  `SetDesiredCapacity` to 1 and polls the target group every 2 seconds until
  the new server is `healthy`. It records the seconds from that call to the
  EC2 launch time and to healthy, then scales back to 0 and waits until the
  group and target group are empty. The boot mode in the report comes from
  the Terraform outputs, not from a command-line flag.
- **Healthy means `/healthz`.** The target group checks only the process
  (ADR 0003), so the measurement ends when the app is serving, whether or
  not the database is writable. That matches the pilot-light case, where
  promotion runs in parallel.
- **Reports** are written to `reports/drills/` with `"kind": "boot_time"`
  and committed like drill reports. `scripts/summarize.py` shows them in a
  separate table, pooling every round for each boot mode.

## Alternatives considered

- **Measuring through the whole failover workflow.** Promotion takes
  minutes and runs at the same time, so it would hide the difference.
- **Pulling a prebuilt wheel from S3 instead of cloning the repo.** Faster
  in `configure` mode, but then the two modes would not run the same
  steps, and it needs a bucket the plan does not have.
- **A separate Terraform environment for the experiment.** More code to
  keep in step with `envs/drill` for a one-off session.

## Consequences

- `configure` mode depends on GitHub, PyPI, Ansible Galaxy and the Amazon
  Linux repositories through the NAT gateway at boot. A slow or failed
  download makes that round slower or makes it time out (20 minutes), which
  is part of what the experiment shows.
- The playbook disables sshd and applies updates on every boot in that
  mode, the same as during a Packer build.
- One session builds the drill environment with `standby_app_count=0` and
  `auto_failover=false`, runs five rounds, applies again with
  `standby_boot_mode=configure`, runs five more and destroys. The
  environment includes the read replica, because the app servers read
  their settings from the standby's SSM parameters, which the database
  module creates.
