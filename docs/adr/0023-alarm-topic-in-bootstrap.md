# 0023. The alarm topic lives in the bootstrap stack

- **Status:** accepted
- **Date:** 2026-12-09

## Context

ADR 0016 put the `bix-alarms` SNS topic and its email subscription in the
drill environment. Every drill builds the environment from scratch, so
every build made a new subscription, and AWS sent a new confirmation email.
Until someone clicked it, that drill's alarms reached nobody. Game days run
unattended from GitHub Actions, so in practice no drill would deliver an
alarm.

## Decision

- The topic `bix-alarms` in `us-west-1` and one email subscription per
  address in `alarm_emails` (default `arnavsx3dev@gmail.com`) are created
  by the bootstrap stack.
- The drill environment looks the topic up by name and passes it to its
  alarms. It no longer has an `alarm_email` variable.

## Alternatives considered

- **Keep the topic in the drill environment.** A confirmation email per
  build, and no alarms from unattended game days.
- **Pass the address to every game day and confirm each time.** Same
  problem, with a person in the loop for every drill.

## Consequences

- The address is confirmed once and gets alarms from every drill.
- The topic outlives the drill environment, like the state bucket and the
  hosted zone. SNS topics have no standing charge, and email notifications
  are within the free tier at this volume.
- Building the drill environment needs the bootstrap stack applied first,
  which it already did for the state bucket and roles.
