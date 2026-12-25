# Architecture: live matching across several replicas (Phase 3)

Phase 2 (`docker-compose.yml`) already has one `api` container, one `web`
container, and one Postgres. That's still fine for one `api` replica. The
problem Phase 3 solves: before this, `MatchingEngine.run_forever()` and
the per-connection `/matches` subscriber queues (`app/matching/engine.py`)
all lived *inside* that one API process. A second `api` replica would
have its own, completely separate `MatchingEngine` instance -- its own
empty pool, its own subscriber list -- so a rider talking to replica A and
a rider talking to replica B could never be scored against each other, and
even if they somehow were, only the replica that happened to find the
match could ever tell its own WebSocket clients about it.

## The fix: one matcher, Postgres LISTEN/NOTIFY, N stateless-for-matching replicas

- Exactly **one** `matcher` process (`app/matcher_main.py`) now runs the
  real `MatchingEngine` -- the only pool, the only place `on_new_request()`
  is ever called for real traffic. One replica, same reason the embedded
  pipeline was always one event loop per process: nothing in this engine
  partitions work between two writers.
- Every `api` replica stops matching anything itself. It only:
  1. Stores a new/cancelled request in Postgres (unchanged -- TASKS.md #9),
     then tells the matcher over `NOTIFY` that something changed.
  2. LISTENs for the matcher's own `NOTIFY` when a match is found, and
     relays it to whichever of *its own* connected `/matches` WebSocket
     clients are watching one of the two ids -- the exact same
     `subscribe()`/`_subscribers` fan-out `run_forever()` always did, just
     fed by Postgres instead of this process's own pipeline.
- No new paid infrastructure: LISTEN/NOTIFY is a feature of the one
  Postgres this app already depends on, not a message broker.

This is `MATCHER_MODE=external` (`app/main.py`, `app/live_matching.py`).
`MATCHER_MODE=embedded` -- the default, and what every test still runs as
-- is the pre-Phase-3 behavior, completely unchanged: one process runs its
own engine, fed directly, no Postgres NOTIFY involved at all. A single
`docker compose up` replica has no reason to split itself across two
containers just to talk to itself over the network, so Phase 4's
multi-replica Kubernetes deployment is the first place `external` mode is
actually the one running in anger; `docker-compose.yml` here switches
`api` to it anyway, specifically so this phase's own plumbing (the
`matcher` service, the three channels below) is exercised by `make up`
before Phase 4 ever needs it to work unattended in a cluster.

## The three channels

| Channel | Sender | Receiver | Payload | Meaning |
|---|---|---|---|---|
| `fairfax_new_request` | any `api` replica | the matcher | request id | "I just stored this -- go score it" |
| `fairfax_request_cancelled` | any `api` replica | the matcher | request id | "drop this id from the live pool" |
| `fairfax_match_found` | the matcher | every `api` replica | `MatchGroup` JSON | "this pair just matched -- relay it to your own clients" |

`app/notify.py` is the one piece of plumbing shared by every sender and
receiver above: `notify()` for the SQL `NOTIFY` itself (through the same
SQLAlchemy session factory every other write already uses -- no second
connection pool just to send one), and `PostgresListener` for the
receiving side (a single long-lived psycopg2 connection in autocommit
mode, bridged onto asyncio via `loop.add_reader` on its socket -- the
usual way to await a `NOTIFY` without polling or a second, async-native
driver alongside the sync psycopg2 this app uses everywhere else).

## Nothing is lost to a dropped NOTIFY

Postgres never queues or replays a `NOTIFY` for a connection that wasn't
LISTENing yet, or that briefly dropped. Two independent safety nets, so a
single missed notification is a bounded delay, never a stranded request:

- **The matcher's own periodic reconciliation** (`app/matcher_main.py`,
  `RECONCILE_INTERVAL_SECONDS`, default 15s): re-scans
  `store.list_open()` for any `OPEN` request its own pool
  (`engine.pool_ids()`) doesn't have yet, and feeds it through
  `on_new_request()` exactly as a fresh `NEW_REQUEST_CHANNEL` arrival
  would. Also what seeds the pool from scratch at startup, so a freshly
  started (or restarted) matcher resumes matching requests posted before
  it existed, not just ones that arrive afterward.
- **The client's own fallback status poll**
  (`frontend/src/pages/MyRequest.tsx`'s `STATUS_POLL_INTERVAL_MS`,
  unchanged from Phase 1): every match is already durably committed in
  Postgres (`store.save_pair_if_both_open()`) by the time the matcher ever
  `NOTIFY`s about it, so even if an `api` replica's own relay listener
  misses that `NOTIFY` entirely (a brief connection drop,
  `app/live_matching.py`'s `relay_matches_forever()` reconnecting), the
  client's own 5-second poll of `GET /requests/{id}/mine` still picks up
  the real status within a few seconds. This is also what covers "an API
  replica restarts and a client has to reconnect" -- the client's own
  WebSocket reconnect-with-backoff (already built in Phase 1) and this
  fallback poll together mean a dropped connection is never the only way
  a match could reach the client.

Both listener loops (`app/matcher_main.py`'s and
`app/live_matching.py`'s) also wrap their own `PostgresListener` in an
outer retry loop, so a dropped Postgres connection reconnects after a
short delay instead of silently ending that background task for good.

## Diagram

```mermaid
sequenceDiagram
    participant RiderA as Rider A's browser
    participant ApiA as api replica A
    participant DB as Postgres
    participant Matcher as matcher (1 replica)
    participant ApiB as api replica B
    participant RiderB as Rider B's browser

    RiderA->>ApiA: POST /requests (rider A)
    ApiA->>DB: INSERT ride_requests (status=open)
    ApiA->>DB: NOTIFY fairfax_new_request(A.id)
    RiderA->>ApiA: WS /matches, register(A.id)

    RiderB->>ApiB: POST /requests (rider B)
    ApiB->>DB: INSERT ride_requests (status=open)
    ApiB->>DB: NOTIFY fairfax_new_request(B.id)
    RiderB->>ApiB: WS /matches, register(B.id)

    DB-->>Matcher: LISTEN fairfax_new_request -> A.id
    Matcher->>DB: SELECT ride_requests WHERE id=A.id
    Matcher->>Matcher: on_new_request(A) -- pools it, no candidate yet

    DB-->>Matcher: LISTEN fairfax_new_request -> B.id
    Matcher->>DB: SELECT ride_requests WHERE id=B.id
    Matcher->>Matcher: on_new_request(B) -- matches A and B
    Matcher->>DB: UPDATE both rows (status=matched), atomically
    Matcher->>DB: NOTIFY fairfax_match_found({A.id, B.id, score, reason})

    DB-->>ApiA: LISTEN fairfax_match_found -> MatchGroup
    ApiA->>RiderA: WS message (A.id is in request_ids)
    DB-->>ApiB: LISTEN fairfax_match_found -> MatchGroup
    ApiB->>RiderB: WS message (B.id is in request_ids)
```

## What a restart actually loses

- **The matcher restarts.** Its in-memory pool is gone, but every `OPEN`
  request is still a row in Postgres -- the periodic reconciliation sweep
  above rebuilds the pool from the store on startup, same as a normal
  reconcile pass. No request is permanently stranded; worst case is a
  `RECONCILE_INTERVAL_SECONDS`-ish delay before a request posted during
  the matcher's downtime gets matched. Covered by
  `tests/test_live_matching_replicas.py::test_a_request_posted_before_the_matcher_starts_still_gets_matched`.
- **An `api` replica restarts.** It never held any matching state to
  begin with (`MATCHER_MODE=external`) -- only its own WebSocket
  connections, which die with the process either way. The client's
  reconnect-with-backoff plus fallback status poll (above) is what
  recovers for it; nothing server-side needs to "remember" a dropped
  connection.

## Tests

`tests/test_live_matching_replicas.py` is the integration test this
phase's acceptance criterion asks for: two independent FastAPI app
instances (`app.main.create_app()`, each with its own `app.state` --
store, engine, dispatcher, background relay task, exactly what two real
containers would each have) plus the real `app.matcher_main.run()`
coroutine on its own thread/event loop, all three talking only to the one
real test Postgres database. A rider registered on replica A's `/matches`
and a rider registered on replica B's both receive their match. A second
test proves the matcher-restart case above. What this doesn't exercise is
process/container *boundary* mechanics (three real OS processes instead
of three concurrently-running event loops in one test process) --
`docker-compose.yml`'s `matcher` service is the real three-process
topology for `make up` and CI's `docker.yml` to exercise instead.

## Kubernetes (Phase 4): the same topology, just orchestrated

`k8s/` doesn't change anything about the design above -- it's the exact
same three roles (`api`, `matcher`, `web`), the exact same Postgres
LISTEN/NOTIFY fan-out, just expressed as Kubernetes objects instead of
Compose services:

- **`api`** is a Deployment with **2 replicas** behind a `ClusterIP`
  Service named `api` -- this is the first place `MATCHER_MODE=external`
  actually runs with more than one `api` replica for real, not just in
  `docker-compose.yml`'s single-replica exercise of the same wiring.
  A `HorizontalPodAutoscaler` can scale it to 5 on CPU (needs the
  cluster's metrics-server, which kind doesn't ship -- see
  `k8s/base/api-hpa.yaml`), and a `PodDisruptionBudget` keeps at least one
  `api` Pod up through a voluntary node drain.
- **`matcher`** is a Deployment pinned to **1 replica**, `strategy:
  Recreate` (not the default rolling update) so a deploy never briefly
  runs two matchers at once -- the one thing this process can't tolerate.
  Its `PodDisruptionBudget` sets `maxUnavailable: 0`: Kubernetes won't
  voluntarily evict the only matcher Pod until it has somewhere to
  reschedule it, rather than leaving the pool with no matcher for however
  long a drain takes. It has no Service in front of it (nothing routes
  traffic *to* it), so its readiness/liveness probes are both a plain
  `/proc` process check (see `k8s/base/matcher-deployment.yaml`'s own
  comment) instead of an HTTP endpoint it doesn't have.
- **`web`** is a Deployment (2 replicas) whose nginx does exactly what
  `frontend/nginx.conf` already does in Compose: serve the built SPA and
  reverse-proxy `/requests`, `/geocode` and `/matches` to the `api`
  Service. The `api` k8s Service is deliberately named `api` (matching
  the Compose service name) so that proxy config needs zero Kubernetes
  awareness at all.
- **Ingress** (ingress-nginx) only has one rule, forwarding everything to
  `web` -- the browser already only talks to one origin thanks to `web`'s
  own reverse proxy, so the Ingress has no reason to duplicate that
  routing a second time.
- **Migration** is a batch `Job` (`alembic upgrade head`), the same
  one-off-before-the-replicas-start job `docker-compose.yml`'s `migrate`
  service already is, so several `api` Pods starting together still never
  race each other against the same schema.
- **Postgres** is a `StatefulSet`, **local/kind overlay only**
  (`k8s/overlays/local/`) -- a real deploy (Phase 5) uses RDS instead.

**Ordering across all three roles' readiness and the migration Job is
scripted, not enforced inside the cluster** (`.github/workflows/k8s.yml`:
apply, wait for the Job to complete, *then* check rollout status and run
the smoke test) -- the same "migrate, then roll the services" sequencing
docs/BUILD_PLAN.md's Phase 6 already plans for the real ECS deploy
pipeline, just scripted here instead of built as an in-cluster
dependency (an initContainer polling the Job's status through the
Kubernetes API, with the RBAC that needs, would do the same job but adds
a moving part this demo-scale cluster doesn't need yet).

See `k8s/base/kustomization.yaml` and `k8s/overlays/local/kustomization.yaml`
for the full resource list, and their own file comments for why the
Secret is deliberately not defined in `base/` (ConfigMap/Secret split,
`k8s/base/configmap.yaml`'s comment) and why `secret.env.example` lives in
the overlay rather than next to it.

## AWS (Phase 5): the real staging environment -- in progress

`infra/terraform/` is where Kubernetes's `local`/kind overlay above gets
a real counterpart: `aws_ecs_fargate` services instead of Pods,
`aws_rds_instance` instead of the kind-only Postgres `StatefulSet`, an
ALB instead of ingress-nginx. TASKS.md #91 tracks this phase; as of this
run, `infra/terraform/bootstrap/` (the S3 bucket + DynamoDB table every
environment's own state locks against, applied by hand once) plus six
modules are wired into `infra/terraform/environments/staging/`:

- **`modules/network`**: a VPC across 2 AZs. Public subnets hold the ALB
  and the Fargate tasks; private subnets hold only RDS. No NAT
  Gateway -- `docs/BUILD_PLAN.md` explicitly asks to avoid that cost, so
  Fargate tasks get a public IP instead and reach ECR/CloudWatch over the
  internet directly, same tradeoff the plan calls for. VPC Flow Logs
  (14-day retention, short on purpose -- debugging, not an audit trail)
  and a locked-down default security group are the two pieces of
  "turned on even though nothing asked for them yet" hardening in this
  module.
- **`modules/ecr`**: one repository each for `api`, `matcher` and `web`
  (mirrors `docker-compose.yml`'s three `build:` services), `IMMUTABLE`
  tags, scan-on-push, and a lifecycle policy that expires untagged images
  after 7 days and keeps only the most recent 10 tagged ones per repo.
- **`modules/iam`**: a GitHub Actions OIDC provider plus two roles. The
  read-only "plan" role is trust-scoped to
  `repo:praneethnaidu1910-cmd/Fairfax_RideSharing:*` (any ref in this
  repo, since it never changes anything) and its policy is
  Describe/List/Get only, across exactly the services the modules above
  use, plus read access scoped to just the state bucket and lock table
  (not every S3 bucket/DynamoDB table in the account). The write-capable
  "deploy" role Phase 6's `deploy.yml` will assume is trust-scoped
  tighter still, to `ref:refs/heads/main` only -- no PR branch can ever
  pick it up. Its policy is scoped to exactly the ECR repos, the ECS
  cluster's `migrate` task family and the `api`/`matcher` services, the
  one ECS execution role (via a `PassRole` with an
  `iam:PassedToService` condition so it's only usable by ECS), and the
  frontend S3 bucket/CloudFront distribution -- `RegisterTaskDefinition`
  and `DescribeTaskDefinition` are the only two actions on it scoped to
  `"*"`, because AWS's own IAM model has no resource-level permission
  for either. This role calls the AWS CLI directly to push images, roll
  the two services onto a new task definition revision, run the migrate
  task and sync/invalidate the frontend -- it never runs
  `terraform apply`, so unlike the plan role it carries no Terraform
  state permissions at all.
- **`modules/rds`**: Postgres 16 on `db.t4g.micro`, private subnets
  only, a security group that only opens 5432 to `modules/ecs`'s own
  task security group -- nothing else in the VPC can reach it.
  `manage_master_user_password = true` means AWS creates and
  owns the Secrets Manager secret directly, rather than this module
  generating a password and writing it there itself -- less code, and
  it's the same "password in Secrets Manager" destination
  `docs/BUILD_PLAN.md` asks for either way. A parameter group turns on
  full query logging and requires SSL (`rds.force_ssl`); Performance
  Insights is on, Multi-AZ is off (doubling RDS cost isn't worth it for
  a staging instance BUILD_PLAN.md doesn't ask to be HA).
- **`modules/alb`**: one internet-facing ALB with an HTTP listener that
  only ever redirects to HTTPS, and an HTTPS listener (TLS 1.3 policy,
  `var.certificate_arn` from the manual ACM step) forwarding to a
  single `api` target group. Only one target group, not one per
  role -- unlike `docker-compose.yml`/`k8s/base/ingress.yaml`, there's
  no `web` nginx proxy in front of `api` here, since the React build
  goes straight to `modules/frontend`'s S3/CloudFront instead; and
  `matcher` never takes inbound traffic in any environment
  (`docs/ARCHITECTURE.md`'s Phase 3 section -- it only does Postgres
  LISTEN/NOTIFY). `idle_timeout` is raised to 3600s so the long-lived
  `/matches` WebSocket survives, matching the ingress annotations'
  intent one layer further out. `deregistration_delay` is cut from
  AWS's 300s default to 30s so an ECS rolling deploy doesn't sit idle
  draining connections for 5 minutes per task. Its egress rule, and
  `modules/rds`'s ingress rule above, both point at `modules/ecs`'s own
  task security group now, not a CIDR -- see
  `environments/staging/main.tf`'s own comment on why that isn't a
  circular module dependency.
- **`modules/ecs`**: a Fargate cluster, one `api` service (2 tasks,
  behind `modules/alb`'s target group) and one `matcher` service
  (pinned to 1 task, stop-then-start deploys -- same reasoning as
  `k8s/base/matcher-deployment.yaml`'s `Recreate` strategy, since two
  matcher processes would race each other against the same pool), both
  with the ECS deployment circuit breaker and automatic rollback on,
  plus a `migrate` task definition (not a service -- Phase 6's
  `deploy.yml` runs it once per deploy via `aws ecs run-task`, the same
  "migrate, then roll the services" order `k8s.yml`'s CI already
  follows for the Kubernetes Job). Tasks run in the public subnets
  (no NAT Gateway, same as the ALB) with a security group that only
  accepts inbound from the ALB. `manage_master_user_password`'s secret
  holds only a username/password, not a full connection string, so each
  container's entrypoint builds `DATABASE_URL` itself at start, from
  plain `DB_HOST`/`DB_PORT`/`DB_NAME`/`DB_USER` env vars plus a
  `DB_PASSWORD` injected straight from that secret -- URL-encoding both
  pieces since nothing guarantees the generated password avoids
  characters that are special inside a URL.

- **`modules/frontend`**: a private S3 bucket (no website hosting, no
  public ACL -- CloudFront is the only reader, via Origin Access
  Control) behind a CloudFront distribution. SPA fallback is a pair of
  `custom_error_response` blocks (403 and 404, both rewritten to
  `/index.html` at 200) rather than a server doing it, since there's no
  server left in this request path -- same intent as
  `frontend/nginx.conf`'s `try_files` and `k8s/base/ingress.yaml`'s
  single-backend routing. Geo-restricted to the US (a real fit for
  `docs/SCOPE.md`'s one Fairfax/Northern Virginia audience, not just a
  checkov box to tick). Works over its own `*.cloudfront.net` domain
  with CloudFront's default certificate the moment it's applied --
  unlike `modules/alb`, it doesn't block on the manual domain/ACM step;
  `domain_name`/`certificate_arn` are both optional, for once that step
  happens. Uploading the actual build and invalidating the
  distribution's cache is Phase 6's `deploy.yml` job, not this module.

- **`modules/observability`**: one SNS topic (`alerts`), encrypted with
  the AWS-managed SNS key, that three CloudWatch alarms and an AWS
  Budgets budget all notify -- one topic, not one per signal, since this
  is a one-person staging environment, not a team with per-signal
  on-call routing to build. The alarms: ALB target-generated 5xx count
  (`HTTPCode_Target_5XX_Count`, not the ELB's own `HTTPCode_ELB_5XX_Count`,
  so a bad response from the app itself is what trips it, not something
  like an oversized header the ALB rejects before `api` ever sees it),
  target-group `UnHealthyHostCount` (3 straight 1-minute checks, so a
  rolling deploy's brief draining window through `modules/alb`'s
  `deregistration_delay_seconds` doesn't trip it), and RDS
  `CPUUtilization`. The budget's dollar amount
  (`budget_amount_usd`) has no default, same as `modules/alb`'s
  `certificate_arn` -- a real spending limit is a decision only I get
  to make, not one a run should guess at. A Budgets-to-SNS notification
  needs an SNS topic policy granting `budgets.amazonaws.com` publish
  rights (confirmed against AWS's own docs, not assumed -- this sandbox
  can't apply either resource to check against a real account), which
  this module also writes. `alarm_email` is optional and defaults to
  null: Terraform can create an `aws_sns_topic_subscription`, but only a
  person clicking AWS's confirmation email can actually confirm it, so
  alarms exist and show in the CloudWatch console either way, they just
  don't reach an inbox until that's set and confirmed.

`.github/workflows/terraform.yml` now runs `fmt`/`validate`/`tflint`/
`checkov` on every push/PR touching `infra/terraform/**`, plus a
PR-only `plan` job (assumes `modules/iam`'s `github_actions_plan` role
over OIDC, posts the plan as an updated-in-place PR comment) that
deliberately no-ops until the AWS account exists and its secrets/
variables are set. Still to come (not yet written): `deploy.yml`
itself -- `modules/iam`'s `github_actions_deploy` role it will assume
is already written, but the workflow file is Phase 6's own scope, not
this phase's. This phase's actual acceptance criterion ("the plan is
clean in CI") still needs a real green run on an actual PR against a
real AWS account, which needs me.
See TASKS.md #91 for exactly what's done, what's pending, and the
hosting-option/manual steps that are mine, not a run's, to do.
