# Build Plan: Fairfax RideSharing, from scaffolding to a production-grade app

Hand this whole file to Claude Code from the root of the `Fairfax_RideSharing` repo.

## Goal

Turn the existing backend (matching engine, FastAPI, Postgres, Alembic, WebSocket live matches, 226 tests) into a real, working, deployed web app with:

- A React + TypeScript frontend with real UI/UX (mobile-first, accessible)
- Containers (Docker, Docker Compose) and Kubernetes manifests tested in CI
- Live matching that works with more than one API replica
- AWS infrastructure written in Terraform
- CI/CD in GitHub Actions: test, scan, build, deploy, smoke test
- Logging, health checks, a load test, and docs with measured results

## Ground rules for Claude Code (read first)

1. **Read `SCOPE.md`, `TASKS.md` and `docs/MATCHING_ALGORITHM.md` before writing code.** Stay inside Phase 1 scope. Do not build anything SCOPE.md lists as Phase 2 (payments, SMS/OTP, native apps, multi-region, moderation tooling).
2. **Do not change matching or scoring behavior.** The engine and its tests are the core. All existing tests must stay green after every phase.
3. **Privacy rules from SCOPE.md are hard requirements in the UI too.** Before a match, show only the coarse area and fuzzed time window. Never show an exact address or contact info to anyone except the two matched parties.
4. **One phase per branch and pull request** (`feat/phase-N-short-name`). Never commit to `main`. I review and merge by hand.
5. **Stop and ask me for anything that needs an account, billing, a domain, or a secret.** Those steps are marked **MANUAL** below. Never create accounts, enter payment details, or commit secrets. Write code and Terraform that read secrets from environment variables or AWS Secrets Manager.
6. Add each phase to `TASKS.md` as a numbered task (starting at 85) in the file's existing style, and move it to "Done" with the commit hash when its acceptance checks pass.
7. Run the acceptance checks yourself before calling a phase done. If a phase turns out bigger than it looks, commit what works and leave a note instead of pushing through.
8. Record every measured number (test counts, coverage, Lighthouse scores, load-test results) in `docs/RESULTS.md` with the date and the command that produced it. Never invent numbers.

## Decisions I make before you start (MANUAL)

- **Hosting budget.** Default is Option A below. Check the AWS Pricing Calculator for current prices before applying.
  - **Option A (default):** ECS Fargate + Application Load Balancer + RDS Postgres + S3/CloudFront. Strongest for the resume. Costs roughly tens of dollars a month.
  - **Option B (budget):** one small EC2 instance running Docker Compose with Caddy for HTTPS, plus Terraform for the VPC, instance, security groups and backups. Much cheaper, less impressive.
- **Domain name** (optional): needed for a custom HTTPS URL; otherwise use the CloudFront and ALB default domains.
- **Real users or demo only:** TASKS.md #19 (the Virginia legal question) is still open. Until I decide, deploy as a demo/staging environment, not an announcement to the community.

---

## Phase 0: Repo hygiene and backend CI (about half a day)

- Update `README.md`: remove "Scaffolding stage", add a one-paragraph summary, a features list, a "Run locally" section, and the current test count.
- Add `.github/workflows/backend.yml`: Python 3.11, a Postgres 16 service container, `alembic upgrade head`, then `pytest` with coverage (`pytest-cov`), and upload the coverage report.
- Add `ruff` (lint and format check) and run it in CI. Fix only what it flags; no behavior changes.
- Add `gitleaks` (secret scanning) to CI.
- Add a `Makefile` with `make test`, `make lint`, `make up`, `make down`.

**Acceptance:** CI is green on the PR, with all 226 tests passing and coverage recorded in `docs/RESULTS.md`.

## Phase 1: React + TypeScript frontend (about 3 to 5 days)

Create `frontend/` with Vite, React 18, TypeScript in strict mode, React Router, TanStack Query for API calls, and react-hook-form with zod for forms. Style with CSS Modules plus a small set of design tokens as CSS variables (colors, spacing, type scale), with no UI kit, so the HTML/CSS work is visible.

**Pages** (use the existing JSON API and `/matches` WebSocket; add a JSON endpoint only if one is genuinely missing, reusing `create_request()` and the `privacy.py` helpers rather than a second code path):

1. **Home:** what the app does, a "Post a ride" button, and a link to Browse.
2. **Post a ride:** a short multi-step form (where from, where to, one-off or recurring with weekday picker, time window, seats, contact). Inline validation, plain-language errors, a place search backed by `/geocode`, and a review step before submit.
3. **Browse:** open requests as cards showing coarse area, direction, time window, seats and a status badge (open / matched / expired). Filters for area, day and seats. Clear empty and loading states.
4. **My request:** live status over the WebSocket, with automatic reconnect and backoff, a "connection lost, retrying" banner, and the match reveal (counterpart contact shown only after a mutual match). Cancel button with confirmation.
5. **Report a problem:** uses the existing report endpoint.
6. **Optional map:** Leaflet with OpenStreetMap tiles to drop a pin. Show only coarse areas to others, never the pin. Follow the OSM tile usage policy and show attribution.

**UX requirements:**

- Mobile-first: works at 360px wide (most users will come from a phone and WhatsApp).
- Accessibility to WCAG 2.1 AA: labeled inputs, keyboard navigation, visible focus, color contrast, and ARIA live regions for status changes.
- Every API call has loading, empty, error and success states. No blank screens.

**Tests:**

- Vitest + React Testing Library for components and form validation.
- Playwright end-to-end tests at a phone viewport and a desktop viewport: post a request, see it in Browse, two riders match and both see the reveal, cancel, and the validation errors.
- Lighthouse CI on Home, Post and Browse. Targets: accessibility 95 or higher, performance 90 or higher on mobile. Record the real scores.

Once the React pages match what the Jinja pages do, remove the Jinja routes and templates in a separate commit. Keep the JSON API.

**Acceptance:** `npm run lint`, `typecheck`, `test` and `build` pass; Playwright passes against the local stack; Lighthouse scores are recorded in `docs/RESULTS.md`.

## Phase 2: Containers and the local full stack (about 1 day)

- Make `backend/Dockerfile` a multi-stage build that runs as a non-root user, with a `HEALTHCHECK`.
- Add `frontend/Dockerfile`: build with Node, serve the static files with nginx (with a SPA fallback and gzip).
- Add a root `docker-compose.yml` with postgres, api, web, and (after Phase 3) matcher. Include healthchecks and `depends_on` conditions, read config from a `.env.example` file, and never commit a real `.env`.
- Move database migrations out of the API container start command into a one-off `migrate` service (and later a Kubernetes Job and ECS task), so several API replicas never race to migrate.
- Add a Trivy image scan to CI that fails on critical vulnerabilities.

**Acceptance:** `make up` starts the whole app at `http://localhost`, and the Playwright suite passes against it.

## Phase 3: Live matching that works with several replicas (about 2 to 3 days)

Today `engine.run_forever()` and the WebSocket subscriber queues live inside one API process, so a second API replica would never see matches from the first one.

- Split out a **matcher worker** (exactly one replica) that runs the matching pipeline.
- Fan matches out to every API replica with **Postgres LISTEN/NOTIFY**, so no extra paid service is needed. Each API replica relays matches to its own WebSocket clients.
- Keep the existing privacy rule that a match is delivered only to its two parties.
- Handle graceful shutdown and reconnects. Make sure no match is lost when an API replica restarts, by having clients re-fetch their status on reconnect.

**Tests:** an integration test with two API instances and one matcher. A rider connected to instance A and a rider connected to instance B both receive their match. Also a restart test.

**Acceptance:** all old and new tests are green, and the design is documented in `docs/ARCHITECTURE.md` with a Mermaid diagram.

## Phase 4: Kubernetes (about 1 to 2 days)

Create `k8s/` using Kustomize (a `base/` plus a `local/` overlay):

- Deployments for api (2 replicas), matcher (1 replica) and web; Services; and an Ingress (ingress-nginx) with WebSocket support.
- A ConfigMap and Secret, with the Secret values supplied at deploy time and never committed.
- Readiness and liveness probes, resource requests and limits, a HorizontalPodAutoscaler for api, a PodDisruptionBudget, and a migration Job.
- A Postgres StatefulSet for the local overlay only.

Add `.github/workflows/k8s.yml`: create a **kind** cluster, load the images, apply the overlay, wait for rollout, then run a smoke test and a short Playwright subset through the Ingress.

**Acceptance:** the kind job is green in CI. (No paid EKS cluster; that is deliberate, for cost.)

## Phase 5: AWS infrastructure in Terraform (about 3 to 4 days, plus MANUAL steps)

Create `infra/terraform/` with modules and one `staging` environment.

- **network:** a VPC across 2 availability zones, public subnets for the ALB and Fargate tasks, and private subnets for RDS. Avoid a NAT Gateway unless I approve the cost.
- **ecr:** repositories for api, matcher and web, with lifecycle rules.
- **ecs:** a Fargate cluster with api and matcher services, the ECS deployment circuit breaker with rollback, and a migration task definition.
- **alb:** HTTPS with an ACM certificate, the idle timeout raised for WebSockets, and health checks on `/healthz`.
- **rds:** Postgres 16 on a small instance, encrypted, not publicly accessible, with 7-day backups and its password in Secrets Manager.
- **frontend:** a private S3 bucket behind CloudFront with Origin Access Control, plus an SPA fallback.
- **observability:** CloudWatch log groups with retention, alarms for 5xx errors, unhealthy hosts and RDS CPU, and an **AWS Budgets alarm** at a dollar amount I choose.
- **iam:** a GitHub Actions OIDC role with least-privilege permissions, so there are no long-lived AWS keys.
- **Remote state:** an S3 backend with locking, set up through a small `bootstrap/` folder.

In CI, run `terraform fmt -check`, `validate`, `tflint` and `checkov` on every PR, and post the `terraform plan` output as a PR comment.

**MANUAL (me):** create the AWS account, turn on MFA, set the billing alarm, run the bootstrap, run the first `terraform apply`, and validate the ACM certificate and domain.

**Acceptance:** the plan is clean in CI, and after my apply the app is reachable at a real HTTPS URL from a phone.

## Phase 6: CI/CD pipeline (about 1 to 2 days)

- **`ci.yml`** (every PR): backend lint, tests and coverage; frontend lint, typecheck, tests and build; Playwright against Docker Compose; image builds with Trivy scans.
- **`deploy.yml`** (merge to `main`, using a GitHub Environment that needs my approval):
  1. Build the images and push them to ECR, tagged with the git SHA.
  2. Run the migration task.
  3. Roll the ECS services.
  4. Upload the frontend to S3 and invalidate CloudFront.
  5. Smoke-test the live URL.
  6. Let the circuit breaker roll back automatically on failure.
- Add Dependabot for pip, npm, GitHub Actions and Terraform.
- Document the branch protection settings I should turn on (required checks, no direct pushes to main).

**Acceptance:** one full deploy from merge to live URL, with its run linked in `docs/RESULTS.md`.

## Phase 7: Production hardening and a load test (about 1 to 2 days)

- Load settings with `pydantic-settings`, emit structured JSON logs with a request ID, and add `/healthz` (liveness) and `/readyz` (database reachable).
- Rate-limit `POST /requests` and the report endpoint per IP, and add security headers and strict CORS.
- Follow the Nominatim usage policy: cache geocode results in Postgres, throttle to 1 request per second, and keep the identifying User-Agent.
- Run a load test with **k6** or Locust against staging: request creation, browsing, and N concurrent WebSocket clients. Record p50/p95 latency, error rate and the concurrency reached in `docs/RESULTS.md`.
- Write `docs/RUNBOOK.md`: how to deploy, roll back, rotate the database password, read logs, and what each alarm means.

**Acceptance:** the load-test numbers are recorded and no endpoint returns 5xx errors at the tested load.

## Phase 8: Portfolio polish (about half a day)

- README: the live URL, 3 or 4 screenshots or a short GIF, the architecture diagram, CI badges, a tech stack list, and "How to run".
- `docs/RESULTS.md` is the single source for every number I put on my resume.

---

## What this closes for the Cisco Software Engineer (Full Stack / Backend) posting

| Preferred qualification | Covered by |
|---|---|
| JavaScript, TypeScript, HTML, CSS, React, UI/UX | Phase 1 |
| Full-stack, REST APIs, OOP, Git | Phases 1 and 3, the existing API |
| Scalable backend, distributed systems, microservices | Phase 3 (matcher worker, LISTEN/NOTIFY fan-out), Phase 4 |
| Cloud (AWS) and infrastructure as code (Terraform) | Phase 5 |
| Containers (Docker, Kubernetes) | Phases 2 and 4 |
| CI/CD automation | Phases 0, 4, 5 and 6 |

**Total:** about 2.5 to 4 weeks part-time. Phases 0 to 2 alone (about one week) already close the frontend and container gaps. Do them first.
