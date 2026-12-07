---
inclusion: always
---

# Working rules for Bix

## Commit and push after every change

- After each change, or each chunk of closely related changes, commit and push
  to `origin` straight away. Do not leave finished work uncommitted.
- One logical change per commit. Do not mix unrelated changes, for example a
  docs edit and a `.gitignore` fix go in separate commits.
- Before committing, check `git status` and `git diff --staged`.
- Stage files by name. Do not use `git add -A` or `git add .`.
- Never commit secrets, `.env` files, Terraform state, plans or `.tfvars`.
- Never force-push, amend or rebase pushed commits, or skip hooks.
- If a push is rejected, stop and tell the user instead of rewriting history.

## Standing approval

The user has approved all routine work on Bix in advance. Do not ask before
editing files, running builds and tests, committing and pushing, or running
`terraform apply` and `terraform destroy` on Bix environments. The user
reviews the work at the end of each milestone.

Still stop and ask before:

- Anything that would take total AWS spend past the USD 45 budget, or a single
  action expected to cost more than USD 5.
- Changing or deleting AWS resources that are not tagged `project=bix`.
- Changing account, billing, IAM user or Organizations settings, or using
  root credentials.
- Starting a paid service the plan does not list, for example ARC Region
  switch.
- Rewriting git history (already forbidden above).

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/):

```text
type(scope): summary

Optional body explaining why, wrapped at 72 characters.
```

- **Types:** `feat` (new behaviour), `fix` (bug fix), `docs` (documentation
  only), `chore` (repo maintenance, config, dependencies), `ci` (GitHub
  Actions), `build` (Packer, packaging), `refactor` (no behaviour change),
  `test` (tests only), `perf` (performance).
- **Scope** is optional and names the area: `app`, `loadgen`, `ansible`,
  `images`, `failover`, `infra`, `scripts`, `docs`, `ci`, `git`, `kiro`.
- **Summary:** imperative mood, lowercase, no trailing period, at most 72
  characters. "add replica lag alarm", not "Added replica lag alarm."
- Add a body when the reason for the change is not obvious from the diff.
- Mark breaking changes with `!` after the type, for example `feat(infra)!:`.

## Project rules

- Every design choice gets an ADR in `docs/adr/`, copied from
  `0000-template.md` and numbered in sequence.
- No RTO, RPO or cost number is published unless a committed drill report in
  `reports/drills/` produced it.
- When something is described in both `README.md` and `docs/PLAN.md`, update
  both in the same commit.
- Every AWS resource is tagged `project=bix` plus a session ID, and every
  environment must be destroyable. Stay inside the USD 45 budget in
  `docs/PLAN.md`.
