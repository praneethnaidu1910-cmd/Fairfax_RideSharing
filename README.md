# Fairfax RideSharing

[![backend](https://github.com/praneethnaidu1910-cmd/Fairfax_RideSharing/actions/workflows/backend.yml/badge.svg)](https://github.com/praneethnaidu1910-cmd/Fairfax_RideSharing/actions/workflows/backend.yml)
[![frontend](https://github.com/praneethnaidu1910-cmd/Fairfax_RideSharing/actions/workflows/frontend.yml/badge.svg)](https://github.com/praneethnaidu1910-cmd/Fairfax_RideSharing/actions/workflows/frontend.yml)
[![docker](https://github.com/praneethnaidu1910-cmd/Fairfax_RideSharing/actions/workflows/docker.yml/badge.svg)](https://github.com/praneethnaidu1910-cmd/Fairfax_RideSharing/actions/workflows/docker.yml)
[![k8s](https://github.com/praneethnaidu1910-cmd/Fairfax_RideSharing/actions/workflows/k8s.yml/badge.svg)](https://github.com/praneethnaidu1910-cmd/Fairfax_RideSharing/actions/workflows/k8s.yml)
[![compose-e2e](https://github.com/praneethnaidu1910-cmd/Fairfax_RideSharing/actions/workflows/compose-e2e.yml/badge.svg)](https://github.com/praneethnaidu1910-cmd/Fairfax_RideSharing/actions/workflows/compose-e2e.yml)
[![terraform](https://github.com/praneethnaidu1910-cmd/Fairfax_RideSharing/actions/workflows/terraform.yml/badge.svg)](https://github.com/praneethnaidu1910-cmd/Fairfax_RideSharing/actions/workflows/terraform.yml)

These badges show each workflow's latest result on `main`. `deploy.yml` (the
CD pipeline, `.github/workflows/deploy.yml`) has no badge on purpose: it only
runs on a push to `main`, and it skips itself until the AWS settings exist, so
a green result there would not mean anything was deployed.

A ride-pooling app built for a real community: about 1,000 students and
professionals across Fairfax, Ashburn, Herndon, Chantilly, Reston and nearby
Northern Virginia towns who coordinate shared rides in a WhatsApp group today.
In that group, people repost the same request every night, bump it with "still
looking", and sometimes post a full home address to a thousand strangers.

This app swaps that for a structured request form and a matching engine that
pairs riders going the same way at overlapping times, without ever showing
anyone's exact location or contact details before a match.

## Status

**Built, tested, not deployed yet.** The matching engine, JSON API, Postgres
storage, React + TypeScript frontend, Docker Compose stack, multi-replica
live matching, Kubernetes manifests, AWS infrastructure in Terraform and a
CI/CD pipeline are all written (see [docs/BUILD_PLAN.md](docs/BUILD_PLAN.md)
for the 9 phases) -- **284 backend tests and 33 frontend tests passing** (as
of 2027-01-01, `cd backend && pytest` / `cd frontend && npm test -- --run`;
see [docs/RESULTS.md](docs/RESULTS.md)).

Each phase was built on its own branch and merged by pull request. Two things
are still missing: there's no AWS account yet (so the Terraform in
[infra/terraform/](infra/terraform/) has never been applied, and there's no
live URL), and the load test has not been run against a real deployment. It
also isn't open to real users: whether software-mediated cost-splitting counts
as casual carpooling in Virginia is an open legal question that
[SCOPE.md](SCOPE.md) says needs real research first.

How it was built, explained from scratch: [docs/LEARNING_GUIDE.md](docs/LEARNING_GUIDE.md).

## What it does

- **Post a ride.** A request is either a one-off trip or a recurring weekday
  commute, with seats needed and a time window. Typing a place name such as
  "GMU" looks up coordinates through OpenStreetMap's Nominatim.
- **Match riders as requests arrive.** Each new request is compared only with
  nearby pending ones, and a match is pushed to both riders over a WebSocket
  with no page reload.
- **Protect location by design.** Until two riders match, everyone else sees
  only a neighborhood-sized area and a time window widened by 15 minutes on
  each side. Exact pickup, drop-off and contact details go only to the matched
  pair. After 30 days, old requests are reduced to the neighborhood level and
  the contact is cleared (a job you run on a schedule).
- **Cancel, report, expire.** Riders can cancel, anyone can report a problem,
  and one-off requests expire when their window passes.
- **Explain matches.** Each match records why it was made: how far apart
  the pickups and drop-offs are, the difference in direction, and the minutes
  of time overlap.

Frontend: the React app in [frontend/](frontend/) -- Post a ride, Browse,
My request (live status and reveal), Report a problem. API: `POST
/requests`, `GET /requests`, `GET /requests/<id>`, `GET
/requests/<id>/mine`, `POST /requests/<id>/cancel`, `POST
/requests/<id>/report`, `GET /geocode`, `WS /matches`, `GET /healthz`,
`GET /readyz`.

## Architecture

The AWS topology `infra/terraform/environments/staging/` wires together
(not yet applied -- see "Status" above):

```mermaid
flowchart TD
    Browser["Rider's browser"]
    CF["CloudFront + S3\n(modules/frontend)"]
    ALB["ALB, HTTPS only\n(modules/alb)"]
    API["ECS Fargate: api\n(2 tasks, modules/ecs)"]
    Matcher["ECS Fargate: matcher\n(1 task, modules/ecs)"]
    RDS["RDS Postgres 16\n(modules/rds)"]

    Browser -->|static SPA| CF
    Browser -->|JSON + WebSocket| ALB
    ALB --> API
    API -->|store request, NOTIFY| RDS
    RDS -->|LISTEN| Matcher
    Matcher -->|match found, NOTIFY| RDS
    RDS -->|LISTEN, relay over WS| API
```

Locally, `docker-compose.yml` and `k8s/base/` run the same five pieces
(`web` on nginx instead of CloudFront/S3, one Postgres instead of RDS) --
see `docs/ARCHITECTURE.md` for the Phase 3 LISTEN/NOTIFY design behind the
`api`/`matcher` split, with its own sequence diagram.

## How matching works

1. **Bucket.** Locations are turned into [H3](https://h3geo.org/) hexagon
   cells (each side is about 460 m), so a request is only compared with ones in the
   same or nearby cells instead of every other request.
2. **Score.** Each candidate pair gets a weighted score from closeness
   (40%, which drops to zero when pickups or drop-offs are 5 miles apart),
   direction of travel (35%) and time overlap (25%). Hard rules rule a pair
   out first: not enough seats, opposite directions, or time windows that
   don't overlap.
3. **Assign.** Pairs are taken best score first, with no backtracking. This is
   a deliberately simple greedy baseline, and it only forms pairs of riders.
4. **Stay incremental.** A new request only gets scored against its own
   neighborhood in the waiting pool, so the cost doesn't grow with the total
   number of requests.

The reasoning behind each choice is in
[docs/MATCHING_ALGORITHM.md](docs/MATCHING_ALGORITHM.md).

## Built with

**Backend:** Python 3.11, FastAPI, SQLAlchemy, Alembic, PostgreSQL, H3,
WebSockets, pytest, ruff -- see
[backend/requirements.txt](backend/requirements.txt).

**Frontend:** React 18, TypeScript (strict), Vite, React Router, TanStack
Query, react-hook-form + zod, CSS Modules, Vitest + React Testing Library,
Playwright, oxlint -- see [frontend/package.json](frontend/package.json).

**Containers & orchestration:** two multi-stage Dockerfiles
([backend/Dockerfile](backend/Dockerfile),
[frontend/Dockerfile](frontend/Dockerfile), both non-root, build-tested in
the sandbox by actually running them -- see TASKS.md #88), Docker Compose
for a local full stack ([docker-compose.yml](docker-compose.yml)), and
Kubernetes manifests for a multi-replica `api`/single-replica `matcher`
deployment with an HPA and PDBs ([k8s/base/](k8s/base/), tested against a
local `kind` cluster in CI).

**Infrastructure (AWS, written, not yet applied):** Terraform, eight
modules under [infra/terraform/modules/](infra/terraform/modules/) --
`network` (VPC), `ecr`, `iam` (GitHub Actions OIDC, no long-lived keys),
`rds` (Postgres 16), `alb`, `ecs` (Fargate), `frontend` (S3 + CloudFront),
and `observability` (CloudWatch alarms, AWS Budgets) -- `tflint` and
`checkov` clean; see [infra/terraform/README.md](infra/terraform/README.md).

**CI/CD:** seven GitHub Actions workflows under
[.github/workflows/](.github/workflows/) (`backend`, `frontend`, `docker`
with Trivy scanning, `k8s`, `compose-e2e`, `terraform` with `checkov`,
`deploy`) plus Dependabot -- see "CI/CD and branch protection" below.

**Load testing:** Locust ([loadtest/](loadtest/)).

## What it deliberately leaves out

No payments (riders settle up themselves, as they do now), no accounts or
SMS verification (open to join, as the WhatsApp group is), no road routing
(distances are straight-line), and one region only. The reasons are in
[SCOPE.md](SCOPE.md). One consequence worth knowing: because there are no
logins, the id of your own request is what proves you're a match's counterpart.

## Dispatch demo (separate side module)

`backend/app/dispatch/` is a smaller, self-contained module that solves a
different, more familiar problem: matching one rider to the nearest
*available driver* in a fixed fleet (haversine distance, not the
rider-to-rider pooling this project is really about). It's a warm-up
slice, not a replacement for the pooling engine above. See its own
[README](backend/app/dispatch/README.md) for exactly what it does and
doesn't do.

## Running locally

Requests are stored in Postgres (TASKS.md #9), so a running Postgres
instance and a `DATABASE_URL` are required — nothing falls back to
in-memory or SQLite.

```bash
# once: create a database and point DATABASE_URL at it
createdb fairfax_ridesharing
export DATABASE_URL="postgresql+psycopg2://<user>:<password>@127.0.0.1:5432/fairfax_ridesharing"

cd backend
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload
```

```bash
cd backend
pytest
```

The test suite doesn't reuse `DATABASE_URL` above — it defaults (see
`tests/conftest.py`) to a separate local `fairfax_ridesharing_test`
database so test runs never touch dev data, applying the real Alembic
migrations at the start of the run and truncating `ride_requests` between
tests. Override with `DATABASE_URL` if your local Postgres role/database
names differ from the default `fairfax_app`/`fairfax_ridesharing_test`.

## Running the full stack with Docker Compose

This spins up Postgres, a one-off migration, the matcher worker, the API,
and the frontend (built and served by nginx) together — no local Python
or Node install needed.

```bash
cp .env.example .env   # edit it if you want non-default Postgres creds
make up                # docker compose up --build -d
```

The app is then at `http://localhost`. `frontend/nginx.conf` serves the
built SPA and reverse-proxies `/requests`, `/geocode`, and the `/matches`
WebSocket to the `api` container, so the browser only ever talks to one
origin. `make down` tears the stack down; `make logs` tails it.

Live matching itself runs in the separate `matcher` service, not in
`api` — see `docs/ARCHITECTURE.md` for why (Phase 3: more than one `api`
replica needs to share one matching pool, fanned out over Postgres
LISTEN/NOTIFY rather than an in-process queue).

## Running on Kubernetes

`k8s/base/` plus a `k8s/overlays/local/` overlay (Kustomize) run the same
`api`/`matcher`/`web` topology above as Kubernetes Deployments instead of
Compose services, with a Postgres `StatefulSet` for local/kind use only —
see `docs/ARCHITECTURE.md`'s Kubernetes section for how each piece maps
onto the design Phase 3 already built. Needs `kubectl`, `kustomize` and
[`kind`](https://kind.sigs.k8s.io/) (plus ingress-nginx's
[kind-specific manifest](https://kind.sigs.k8s.io/docs/user/ingress/)
for the Ingress):

```bash
kind create cluster --config k8s/kind-config.yaml
kubectl apply -f https://raw.githubusercontent.com/kubernetes/ingress-nginx/controller-v1.11.3/deploy/static/provider/kind/deploy.yaml

docker build -t fairfax-api:local backend
docker build -t fairfax-web:local frontend
kind load docker-image fairfax-api:local
kind load docker-image fairfax-web:local

cp k8s/overlays/local/secret.env.example k8s/overlays/local/secret.env   # edit for non-default creds
kubectl apply -k k8s/overlays/local
```

The app is then at `http://127.0.0.1:8880` (the hostPort `k8s/kind-config.yaml`
maps onto the Ingress). `.github/workflows/k8s.yml` runs this same sequence
in CI against a fresh kind cluster on every PR, including the migration
Job, the rollout waits, a smoke test and a short Playwright subset through
the Ingress.

## Geocoding: place names to coordinates

`GET /geocode?q=<place name>` (TASKS.md #10) wraps Nominatim (OpenStreetMap)
to turn something like "GMU" or "Fairfax Corner" into a `{lat, lng}` — this
is what a client calls *before* `POST /requests`, not a change to that
endpoint's shape. It 404s with a clear error for an unrecognized place
rather than guessing.

Results are cached in Postgres (`geocode_cache` table,
`app/geocode_cache.py`, keyed by a case/whitespace-normalized place name
— Phase 7's "cache geocode results in Postgres" per `docs/BUILD_PLAN.md`)
in front of the real Nominatim call below. A repeat query for a place
someone already looked up is a Postgres read, not a fresh network call —
it also skips the 1-request/second throttle entirely, since nothing
actually hits Nominatim on a cache hit.

`pytest` only exercises this with the real Nominatim call mocked — this
sandbox's own outbound network policy denies `nominatim.openstreetmap.org`
outright, so automated runs can prove the request-shaping and
error-handling logic but not that the live API actually resolves a real
place. That live check is manual, from a machine with normal network
access:

```bash
curl "http://127.0.0.1:8000/geocode?q=George+Mason+University"
# {"lat": 38.83..., "lng": -77.30...} -- plausible Fairfax-area coordinates
curl "http://127.0.0.1:8000/geocode?q=Definitely+Not+A+Real+Place+XYZ"
# 404, clear error, not a silent wrong match
```

## Simulator: watch the sample dataset match in real time

With the server running (`uvicorn app.main:app --reload` from `backend/`),
replay the full sample dataset against it with staggered, compressed timing
and watch match events print as they're found, not just at the end:

```bash
python backend/simulate.py
```

## Manual smoke test: structured intake + live matches

The simulator above is the automated version of this; the walkthrough below
is the same thing done by hand, one request at a time, if you want to see
each step. With the server running (`uvicorn app.main:app --reload` from
`backend/`), open a WebSocket subscriber first so you can watch a match
arrive, then post two compatible requests from another terminal.

```bash
# Terminal 1 -- subscribe to match events (websocat, or any WS client)
websocat ws://127.0.0.1:8000/matches
```

```bash
# Terminal 2 -- two riders on the same Fairfax->Aldie corridor, overlapping
# windows, close-but-not-identical origins
curl -X POST http://127.0.0.1:8000/requests \
  -H "Content-Type: application/json" \
  -d '{
        "rider_id": "rider-a",
        "origin": {"lat": 38.8462, "lng": -77.3064},
        "destination": {"lat": 38.9757, "lng": -77.6122},
        "schedule": {"earliest_departure": "2026-01-01T14:00:00", "latest_departure": "2026-01-01T14:30:00"},
        "seats_needed": 1,
        "contact": "555-0101"
      }'

curl -X POST http://127.0.0.1:8000/requests \
  -H "Content-Type: application/json" \
  -d '{
        "rider_id": "rider-b",
        "origin": {"lat": 38.8500, "lng": -77.3100},
        "destination": {"lat": 38.9757, "lng": -77.6122},
        "schedule": {"earliest_departure": "2026-01-01T14:05:00", "latest_departure": "2026-01-01T14:35:00"},
        "seats_needed": 1,
        "contact": "555-0102"
      }'

# Should show both requests, coarse area + fuzzed window only -- no
# origin/destination lat-lng and no contact field.
curl http://127.0.0.1:8000/requests
```

Terminal 1 should print a `MatchGroup` event (both request ids, a score, and
a reason) shortly after the second `POST` -- that's the incremental matching
engine (TASKS.md #5) picking it up off the real-time pipeline, not a
database poll.

Once matched, fetch either request by id -- pass the *other* rider's id as
`viewer_request_id` to see the post-match reveal (precise location +
contact), or leave it off (or pass your own id) to see the same redacted
view everyone else gets:

```bash
# <request-a-id> / <request-b-id> are the "id" fields from the two POST
# responses above.
curl "http://127.0.0.1:8000/requests/<request-a-id>?viewer_request_id=<request-b-id>"  # full view
curl "http://127.0.0.1:8000/requests/<request-a-id>"                                    # redacted view
```

## Web frontend: submit, browse, and watch for a live match

The UI is the React + TypeScript app in [frontend/](frontend/) (TASKS.md
#87) -- Post a ride, Browse, My request (live status and match reveal over
the `/matches` WebSocket, with reconnect/backoff), and Report a problem,
all talking to the same JSON API documented above. See
[frontend/README.md](frontend/README.md) for how to run it.

The backend used to also serve a server-rendered (Jinja2) version of these
same three pages directly -- `/new`, `/browse`, `/mine/<id>` -- as the
original, no-build-step UI. Those routes, their templates and their
hand-written JavaScript are gone now that the React pages cover the same
ground; the JSON API and the `/matches` WebSocket they both sat on top of
are unchanged.

## Data retention

SCOPE.md flags "real data protection for real location data" as a real
requirement, not just an engineering nice-to-have -- so a matched,
cancelled, or expired request's precise pickup/dropoff and contact info
don't just sit in Postgres forever. `app/retention.py` defines the policy
(`RETENTION_DAYS = 30`, counted from whichever of these happened:
matched, cancelled, or -- for a one-off request only, see
docs/MATCHING_ALGORITHM.md's "Request lifecycle" section -- its window
expiring), and `RequestStore.anonymize_stale()` (`app/store.py`) is what
actually overwrites the stale row: the exact origin/destination point
becomes its own neighborhood-level H3 cell center (the same granularity
every other user already sees pre-match) and `contact` becomes an empty
string. Already-anonymized rows are skipped on every later run.

This doesn't run on its own -- there's no in-app scheduler (same posture
as TASKS.md #14's expiry, except this one has to mutate stored rows, so
it needs a real external trigger). Run it periodically once the app is
deployed, e.g. a daily cron entry:

```bash
cd backend && python scripts/anonymize_stale_requests.py
```

## Deploying

TASKS.md #13 (getting this onto a real public URL) needs a hosting account
and billing, which is a by-hand step, not something an automated run does.
This section is the rest of it -- the part that doesn't touch an account or
spend money, so task 13 itself is just "sign up for hosting and point it at
this."

**Health checks.** `GET /healthz` is liveness only -- is the process up and
able to answer HTTP at all; it always returns `200 {"status": "ok"}` once
the app has started. `GET /readyz` is readiness: it exercises the database
connection (`SELECT 1`) and returns `200 {"status": "ok"}` when Postgres is
reachable or `503 {"status": "error", ...}` when it isn't. A hosting
platform's load balancer / readiness probe should poll `/readyz`; its
liveness probe (the one that restarts a container on failure) should poll
`/healthz`, so a Postgres blip stops traffic without restarting an
otherwise-healthy process.

**Container image.** `backend/Dockerfile` builds the app and runs
`alembic upgrade head` on every container start (a no-op once the schema's
already current) before starting `uvicorn` bound to `0.0.0.0:8000` -- no
`--reload`, since that's a local-dev convenience, not something a
production container needs. `DATABASE_URL` is never baked into the image;
pass it (and `ALLOWED_ORIGINS` below, if needed) as a container env var at
deploy time, same as running locally:

```bash
cd backend
docker build -t fairfax-ridesharing .
docker run -p 8000:8000 \
  -e DATABASE_URL="postgresql+psycopg2://<user>:<password>@<host>:5432/<db>" \
  fairfax-ridesharing
```

Not yet verified by actually building the image -- this sandbox's Docker
daemon can't be started here (no permission to run one inside this
container), the same kind of real environment limitation TASKS.md #10's
geocoding and #12's browser checks already ran into. Worth a real `docker
build`/`docker run` by hand once there's a machine with a working Docker
daemon, before trusting this is the final word on the image.

**CORS.** FastAPI adds no CORS headers unless told to -- browsers block
every cross-origin request by default, which is fine until the frontend is
served from a different origin than the API (e.g. a static site calling a
separately-hosted API). `ALLOWED_ORIGINS` is a comma-separated env var
naming exactly which origin(s) may call this API cross-origin; unset (the
default, same as running locally) means no CORS middleware is added at all
-- restrictive by default, never a wildcard:

```bash
export ALLOWED_ORIGINS="https://your-frontend-domain.example"
```

**Security headers.** Every response carries a fixed set of
browser-hardening headers: `X-Content-Type-Options: nosniff`,
`X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control:
no-store` (this is a JSON API with no HTML of its own to render, and its
bodies are the same coarse-area/fuzzed-time pre-match and exact-contact
post-match data SCOPE.md's privacy rules cover -- nothing a cache or a
frame should hold onto), and `Strict-Transport-Security` for deployments
that actually terminate TLS at the edge (ALB/CloudFront). Not
configurable by env var, unlike CORS above -- there's no legitimate
reason for any deployment of this API to turn these off.

**Rate limiting.** `POST /requests` and `POST /requests/{id}/report` are
each rate-limited per IP, backed by Postgres rather than an in-process
counter -- `api` runs more than one replica behind one load balancer
(Kubernetes/ECS), so a counter kept in just one replica's memory would
only ever catch its own share of an abuser's traffic. Defaults: 20
requests/60s for posting a request, 10/60s for reports, both
configurable via `RATE_LIMIT_WINDOW_SECONDS`,
`RATE_LIMIT_MAX_REQUESTS_PER_WINDOW`, and
`RATE_LIMIT_MAX_REPORTS_PER_WINDOW`. A blocked caller gets a `429` with a
`Retry-After` header. Billed against `X-Forwarded-For`'s
*last* entry -- the one this service's single proxy hop (the ALB,
or `frontend/nginx.conf` in Compose) actually observed, not the first,
which a caller could set to anything -- falling back to the direct
connection's address when nothing is in front of this process at all.
See `backend/app/rate_limit.py`'s own docstring for the full design, and
`docs/KNOWN_ISSUES.md` for a known gap behind Kubernetes' two-hop
Ingress+nginx path.

**Frontend security headers.** `frontend/nginx.conf`'s `location /`
(the one location actually serving something a browser renders --
`/geocode`/`/requests`/`/matches` proxy straight through to the API,
which already sets the headers above on its own responses) carries the
same `X-Content-Type-Options`/`X-Frame-Options`/`Referrer-Policy` plus a
`Content-Security-Policy` scoped to `'self'` everywhere: this SPA has no
CDN, web font, or third-party script, and `VITE_API_BASE_URL` stays `''`
in production, so every real request it makes is same-origin. Verified
by hand against the real `nginx` binary and the real `npm run build`
output (this sandbox has no Docker daemon to build/run the actual
container) -- the headers land correctly on the index page, a static
asset, and a client-side route's SPA-fallback response, and a headless
Chromium load against that same server produced no CSP violation and no
console error.

**Debug.** FastAPI's own `debug` flag already defaults to `False` and
nothing in `app/main.py` turns it on, so there's no production/dev config
split to get wrong here -- noting it since task 18 asked for this to be a
documented, deliberate choice rather than an unexamined default.

## CI/CD and branch protection

Every push/PR runs `backend` (lint, tests, coverage, a `gitleaks` scan),
`frontend` (lint, typecheck, tests, build), `docker` (image builds +
Trivy scans on `backend`/`frontend`), `k8s` (a `kind` cluster + a
Playwright subset through its Ingress), `compose-e2e` (the full
Playwright suite, both viewport projects, against the real
`docker-compose.yml` stack -- including `match-and-reveal.spec.ts` and
`cancel.spec.ts`'s two-browser-context races over the live `/matches`
WebSocket, which `k8s`'s own job deliberately skips) and `terraform`
(`fmt`/`validate`/`tflint`/`checkov`, plus a PR-only plan comment) -- see
`.github/workflows/`. `.github/workflows/deploy.yml` runs on every push
to `main`: it builds and pushes images, runs the database migration,
rolls `api`/`matcher` on ECS, uploads the frontend to S3, invalidates
CloudFront, and smoke-tests the result; it no-ops with a `::notice::`
until the AWS account and its repo secret/variables exist (TASKS.md
#92's "Needs you"). `.github/dependabot.yml` keeps `pip`, `npm`,
`github-actions` and every `terraform` directory's dependencies on a
weekly update schedule.

**Branch protection (do by hand, in GitHub's Settings -> Branches, for
`main`) -- not something an automated run can turn on for itself:**

- Require a pull request before merging (no direct pushes to `main`), with
  required approvals set to 0: I can't approve my own pull request.
- Require these status checks to pass before merging: `backend / test`,
  `backend / gitleaks`, `frontend / test`, both of `docker`'s
  `build-and-scan` matrix checks (one per image, `backend` and
  `frontend`), `k8s / kind` and `compose-e2e / playwright`. GitHub's UI lists
  the exact check names once each workflow has run at least once. Don't
  require the `terraform` jobs (that workflow only runs when infrastructure
  files change, so other pull requests would wait forever) or `deploy` (it
  runs after a merge, so it can't gate one).
- Require branches to be up to date before merging.
- Do not allow force pushes, and do not allow deletion of `main`.
- Leave "require linear history" off. It blocks merge commits, and merge
  commits keep each commit's own date.

## Load testing

`loadtest/locustfile.py` is a [Locust](https://locust.io/) script
exercising request creation, browsing and N concurrent WebSocket
clients watching `/matches` (`docs/BUILD_PLAN.md`'s Phase 7 bullet). See
`loadtest/README.md` for how to run it against a real staging URL and
why `docs/RESULTS.md`'s Phase 7 numbers so far are a local sandbox dry
run, not that real run.
