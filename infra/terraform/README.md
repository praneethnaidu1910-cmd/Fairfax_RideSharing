# Terraform: AWS staging environment (Phase 5)

Hosting Option A from `docs/BUILD_PLAN.md` (the default): ECS Fargate +
ALB + RDS Postgres + S3/CloudFront, in `us-east-1` (N. Virginia -- same
region the app's real users are near).

## Layout

- `bootstrap/`: one-time setup (S3 bucket + DynamoDB table for remote
  state/locking). Uses local state itself -- see its own file comment for
  why. Applied by hand, once, before anything else.
- `modules/`: reusable pieces (`network`, `ecr`, ...).
- `environments/staging/`: the one environment this project has so far,
  composing the modules above with an S3 backend.

## Order of operations (all MANUAL -- see TASKS.md #91's "Needs you")

```bash
# 1. Once, with real AWS credentials:
cd infra/terraform/bootstrap
terraform init
terraform apply -var="state_bucket_name=fairfax-ridesharing-tfstate-<pick-something-unique>"
terraform output   # note state_bucket_name and lock_table_name

# 2. Point the staging environment's backend at what bootstrap just made:
cd ../environments/staging
cp backend.hcl.example backend.hcl   # then edit it with the outputs above
terraform init -backend-config=backend.hcl
terraform plan
terraform apply
```

No step here runs the AWS provider against a real account from an
automated run -- that needs the AWS account, MFA and billing alarm
BUILD_PLAN.md's Phase 5 "MANUAL" section already calls out, none of
which an automated run has or creates.

## What's here vs. not yet

Done: `bootstrap/`, `modules/network`, `modules/ecr`, `modules/iam`
(both the read-only plan role and the write-capable deploy role),
`modules/rds`, `modules/alb`, `modules/ecs`, `modules/frontend`,
`modules/observability`, all wired into `environments/staging/`, plus
`.github/workflows/terraform.yml` (`fmt`/`validate`/`tflint`/`checkov`
on every push/PR, and a PR-only `plan` job that no-ops until the AWS
account exists) and Phase 6's `.github/workflows/deploy.yml` (build and
push images, migrate, roll `api`/`matcher`, upload the frontend to S3,
invalidate CloudFront, smoke-test), which assumes `modules/iam`'s
deploy role and also no-ops on every push to `main` until the AWS
account and its repo variables/secret exist. See TASKS.md #91/#92 and
`docs/ARCHITECTURE.md`'s "AWS (Phase 5)" section.
