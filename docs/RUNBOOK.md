# Runbook

Operating the staging deployment described in `docs/BUILD_PLAN.md` Phases 5
and 6: one ALB in front of two `api` Fargate tasks and one `matcher` task,
one RDS Postgres instance, and the React build served from S3 behind
CloudFront. Everything below assumes that deployment actually exists --
TASKS.md #91/#92's "Needs you" lists (the AWS account, the first
`terraform apply`, the `AWS_DEPLOY_ROLE_ARN` secret and repo variables) are
still open, so none of the AWS-specific commands here have been run against
a real account yet. They're written from the Terraform/CI source
(`infra/terraform/modules/*`, `.github/workflows/deploy.yml`,
`.github/workflows/scripts/roll-ecs-service.sh`), not guessed at -- if
something here turns out to not match reality once the account exists,
fix this file, don't silently work around it.

For the local/VM `docker-compose.yml` stack or the `kind`-based
`k8s/overlays/local` setup, most of "read the logs" below still applies
(see each section's "Compose/k8s" note); deploy/rollback/password rotation
are AWS-specific and don't apply to either.

## Deploy

A deploy is just a merge to `main`. `.github/workflows/deploy.yml` runs on
every push there:

1. `gate` checks that `AWS_DEPLOY_ROLE_ARN` and the ten `ECS_*`/
   `FRONTEND_*`/`PUBLIC_SUBNET_IDS` repo variables are all set. If any is
   missing, the rest of the workflow no-ops with an `::notice::` instead of
   turning `main` red -- see TASKS.md #92's "Needs you" list for what to
   set once the AWS account exists.
2. `build-and-push` builds `backend/Dockerfile` once and pushes it under
   both the `api` and `matcher` ECR repos, and `frontend/Dockerfile` under
   `web`, every tag the git SHA (the ECR repos are immutable, so there's no
   `latest` to re-push).
3. `migrate` registers the `migrate` task definition with the new image and
   runs it once via `aws ecs run-task`, waiting for `tasks-stopped`. A
   non-zero exit code fails the job and stops the deploy before `api`/
   `matcher` ever see the new image.
4. `deploy-services` rolls `api` and `matcher` onto the new image (shared
   `scripts/roll-ecs-service.sh`: read the current task definition, swap in
   the new image for the named container, register, `update-service`, wait
   for `services-stable`).
5. `deploy-frontend` builds the frontend, `aws s3 sync --delete`s it to the
   frontend bucket, and invalidates the whole CloudFront distribution
   (`/*`).
6. `smoke-test` curls `/readyz` through the ALB and `/` through CloudFront,
   if `ALB_DNS_NAME`/`FRONTEND_URL` are set.

Every job past `gate` needs the `production` GitHub Environment's manual
approval (TASKS.md #92's "Needs you" list) the first time it's set up with
required reviewers. There's no `workflow_dispatch` trigger -- the only way
to deploy is to merge to `main`; to redeploy the exact same code (e.g. after
fixing an unrelated CI flake with nothing to change), push an empty commit
or re-run the workflow from the Actions tab.

## Roll back

Two layers, automatic and manual:

- **Automatic, same deploy:** `modules/ecs`'s `api` and `matcher` services
  both set `deployment_circuit_breaker { enable = true, rollback = true }`.
  If the new task definition's tasks never reach a healthy steady state,
  ECS stops the rollout and rolls the service back to the previous task
  definition on its own -- `deploy-services`'s `aws ecs wait
  services-stable` either returns once that's done or the job's own timeout
  trips; either way, check the service's event log
  (`aws ecs describe-services --cluster <cluster> --services <service>
  --query 'services[0].events'`) to see which happened.
- **Manual, a bad deploy that *did* stabilize:** the circuit breaker only
  catches tasks that never come up healthy, not a change that deploys
  clean but is wrong. To roll back by hand:
  1. Find the previous task definition revision:
     `aws ecs list-task-definitions --family-prefix <family> --sort DESC`
     (the family names are the `ECS_API_TASK_FAMILY`/
     `ECS_MATCHER_TASK_FAMILY` repo variables).
  2. Point the service back at it:
     `aws ecs update-service --cluster <cluster> --service <service>
     --task-definition <previous-arn>`, then
     `aws ecs wait services-stable --cluster <cluster> --services <service>`.
  3. Frontend: re-run `aws s3 sync --delete` from the previous commit's
     build (`git checkout <previous-sha> -- frontend && npm ci && npm run
     build` in a clean checkout) and invalidate CloudFront again.
  4. If the bad deploy's migration also needs undoing: every migration
     under `backend/migrations/versions/` has a real `downgrade()`, so run
     the `migrate` task definition's image with `alembic downgrade -1`
     instead of `alembic upgrade head` (the same `aws ecs run-task` call
     `deploy.yml`'s `migrate` job makes, with the task definition's command
     overridden) -- **only if the migration is actually reversible for the
     data that's landed since**; a migration that dropped a column isn't
     safely undoable once rows have been written without it. Read the
     migration before running this.
  5. The usual next step is also reverting the bad commit on `main` so the
     next real deploy doesn't reintroduce it.
- **Compose/k8s:** for `docker-compose.yml`, `git checkout <previous-sha>
  && docker compose up -d --build`. For `k8s/overlays/local`,
  `kubectl rollout undo deployment/api` (and `deployment/web`) -- `matcher`
  uses a `Recreate` strategy, so undo it by re-applying the previous
  image tag rather than `kubectl rollout undo`, which only rewinds a
  `RollingUpdate` history.

## Rotate the database password

`modules/rds` sets `manage_master_user_password = true`: AWS creates and
owns the Secrets Manager secret (`modules/rds`'s `master_user_secret_arn`
output) instead of this repo generating one. To rotate it by hand:

1. `aws secretsmanager rotate-secret --secret-id <master_user_secret_arn>`
   (the ARN is the Terraform output above, or look it up with
   `aws rds describe-db-instances --db-instance-identifier <id> --query
   'DBInstances[0].MasterUserSecret.SecretArn'`). AWS runs its own
   RDS-native rotation Lambda and updates both the secret and the database
   user's password together.
2. The rotation only changes what's in Secrets Manager -- `api`/`matcher`/
   `migrate` each resolve `DB_PASSWORD` from that secret via the task
   definition's `secrets` block (`modules/ecs/main.tf`) once, at container
   start (see `modules/ecs/templates/entrypoint.sh.tpl`), not on every
   request. Already-running tasks keep using the old password until they
   restart. Force that: `aws ecs update-service --cluster <cluster>
   --service <service> --force-new-deployment` for `api` and `matcher`
   (no image change, just a restart). Skip `migrate` -- it's a one-off
   task, not a service, and reads the current secret value the next time
   `deploy.yml` runs it anyway.
3. Confirm: `aws ecs wait services-stable` on both, then the usual
   `/readyz` smoke test.

There's no rotation *schedule* configured (`manage_master_user_password`
alone doesn't add one) -- this is a manual, on-demand procedure, not
something that happens on its own.

## Read the logs

Every `api`/`matcher`/`migrate` container ships to CloudWatch via the
`awslogs` driver (`modules/ecs`):

- `/ecs/<name_prefix>/api` (stream prefix `api`)
- `/ecs/<name_prefix>/matcher` (stream prefix `matcher`; the `migrate`
  one-off task also logs here, stream prefix `migrate`)
- `/aws/rds/instance/<name_prefix>-postgres/postgresql` (RDS's own export,
  `modules/rds`'s `enabled_cloudwatch_logs_exports`) -- every statement,
  since `log_statement = all`/`log_min_duration_statement = 0` are set on
  the instance's parameter group.

Everything in the `api`/`matcher` groups is one JSON object per line
(`backend/app/logging_config.py`, TASKS.md #93) with a `request_id` field
that's the same for every line one HTTP request produced -- including
`app/matching/engine.py`'s/`app/live_matching.py`'s own log lines when
they fire inside that request. To follow one request end to end:
`aws logs filter-log-events --log-group-name /ecs/<name_prefix>/api
--filter-pattern '{ $.request_id = "<id>" }'`. The id is also echoed back
on every response as the `X-Request-ID` header, so it's the same id a
browser's network tab or a curl `-i` shows.

All four CloudWatch log groups have a 30-day retention
(`var.log_retention_days`) -- this is a staging app's debugging log, not an
audit trail that needs to outlive that.

**Compose/k8s:** `docker compose logs -f api` (or `matcher`/`web`/`postgres`)
locally; `kubectl logs -f deployment/api` (or `-l app=matcher`) against
`kind`. Neither ships to CloudWatch -- the JSON-lines format and
`request_id` field are the same either way, since `logging_config.py` runs
regardless of where stdout ends up.

## What each alarm means

All four alarms/notifications (`modules/observability`) publish to one SNS
topic (`alerts`) -- there's no per-signal routing, this is a one-person
staging environment:

- **`<name_prefix>-alb-5xx`** -- the `api` service itself returned 5 or
  more 5xx responses (`HTTPCode_Target_5XX_Count`, the app's own 5xxs, not
  `HTTPCode_ELB_5XX_Count`) within a 5-minute window. Start with the
  `/ecs/<name_prefix>/api` log group filtered to `$.level = "ERROR"` around
  the alarm's timestamp; `X-Request-ID` on any reported 5xx response
  narrows it to one request's full log trail.
- **`<name_prefix>-unhealthy-hosts`** -- the ALB's target group
  (`UnHealthyHostCount`) has had at least 1 unhealthy target for 3
  straight 1-minute checks (long enough that a routine rolling deploy's
  drain window doesn't trip it on its own). Check
  `aws ecs describe-services --cluster <cluster> --services
  <ECS_API_SERVICE_NAME> --query 'services[0].events'` first, then whether
  `/readyz` (what the target group's health check polls) is actually
  failing -- a DB connectivity problem shows up here before it shows up as
  5xxs, since a task that can't reach Postgres fails its health check and
  gets pulled from rotation rather than serving errors.
- **`<name_prefix>-rds-cpu`** -- RDS `CPUUtilization` has been above 80%
  for 3 straight 5-minute periods. Check the `postgresql` log group for
  slow queries (`log_min_duration_statement = 0` logs all of them, so this
  is query-shape analysis, not a missing instrumentation problem) before
  reaching for a bigger `instance_class` -- a missing index usually shows
  up as sustained CPU well before real traffic growth would.
- **Budget notifications** -- `modules/observability`'s
  `aws_budgets_budget` fires at 80% and 100% of **actual** monthly spend
  (`budget_actual_threshold_percentages`) and at 100% of **forecasted**
  spend (always on, separately from those two). These are cost signals,
  not availability ones -- a forecasted-spend notification well before
  month's end is the one that's actually actionable in time to do anything
  about it.

Alarm/budget emails only reach an inbox once `alarm_email` is set and its
AWS confirmation link is clicked (TASKS.md #91's "Needs you" list) --
until then every alarm still fires and is visible in the CloudWatch/Budgets
console, it just doesn't page anyone.
