# Results

Every number here is one I actually measured, with the date and the exact
command. Nothing in this file is estimated -- if a phase's acceptance check
can't run in the sandbox that built it (Docker, kind, Terraform, a browser),
the corresponding number stays out until someone runs it for real and adds a
line.

## Phase 0: backend CI

**2026-12-15**, run locally in the sandbox (Python 3.13.18, against a local
Postgres 16) ahead of pushing `.github/workflows/backend.yml`, which pins
Python 3.11 per `docs/BUILD_PLAN.md` and is the actual CI run:

```
cd backend && pytest --cov=app --cov-report=term-missing
```

- 264 passed, 0 failed
- 99% statement coverage (886 statements, 9 missed) -- `app/matching/engine.py`
  97%, `app/router.py` 99%, `app/schemas.py` 99%, `app/store.py` 99%, every
  other module 100%.

```
cd backend && ruff check .
```

- Clean (`select = ["E4", "E7", "E9", "F"]`, see `backend/pyproject.toml`).

**2026-12-16**, after reformatting the backend with `ruff format` (33 files,
mechanical only -- see `docs/KNOWN_ISSUES.md`) and re-running the suite
locally (Python 3.13.18, same local Postgres 16) to confirm nothing changed:

```
cd backend && pytest --cov=app --cov-report=term-missing
```

- 264 passed, 0 failed, 99% statement coverage (886 statements, 9 missed) --
  identical to the 2026-12-15 numbers above.

```
cd backend && ruff check . && ruff format --check .
```

- Both clean.

**2026-12-17**, actual GitHub Actions run on pull request #11
(`.github/workflows/backend.yml`, commit `1913c6d`, run
[50079011619](https://github.com/praneethnaidu1910-cmd/Fairfax_RideSharing/actions/runs/50079011619)):
Python 3.11.18, real Postgres 16 service container, `alembic upgrade head`,
then:

```
pytest --cov=app --cov-report=term-missing --cov-report=xml
```

- 264 passed, 0 failed, 99% statement coverage (886 statements, 9 missed) --
  identical to the numbers measured locally on 2026-12-15/16.

`ruff check .` and `ruff format --check .` -- both clean (the `test` job
ran these as a pre-step and the job succeeded). The `gitleaks` job also
completed with `success`. Both CI jobs (`test`, `gitleaks`) on this commit
are green; the PR is mergeable with no conflicts.

## Phase 1: React + TypeScript frontend

**2026-12-19**, Playwright end-to-end tests, run locally in the sandbox
(Playwright 1.63.0, the real backend against a local Postgres 16, Chromium
pre-installed at `/opt/pw-browsers/chromium`) against `npm run dev`:

```
cd frontend && npx playwright test
```

- 10 passed, 0 failed (5 tests across 4 spec files x 2 projects, `mobile-360` at 360px and
  `desktop-1280`) -- post a ride, Browse showing it, two riders matching and
  both seeing the reveal, cancel with its confirm step, and the empty-submit
  validation errors. Repeated 3 times in a row, same result each time.
- `GET /geocode` is mocked in every spec (`e2e/helpers.ts`'s `mockGeocode`)
  -- this sandbox's own network policy denies `nominatim.openstreetmap.org`
  outright, the same reason the backend's own test suite mocks it (see
  `backend/app/geocoding.py`'s docstring). Every other call (`POST
  /requests`, `GET /requests`, `GET /requests/{id}/mine`, `POST
  /requests/{id}/cancel`, the `/matches` WebSocket) is the real round trip
  against the real backend.

**2026-12-19**, Lighthouse, run locally in the sandbox (`lighthouse` 13.9.1
via `npx`, same pre-installed Chromium, default mobile emulation +
throttling preset) against `npm run build && npm run preview` (the
production build, port 4173):

```
npx lighthouse http://127.0.0.1:4173/ --output json --chrome-flags="--headless --no-sandbox" --only-categories=performance,accessibility --form-factor=mobile --screenEmulation.mobile
npx lighthouse http://127.0.0.1:4173/post --output json --chrome-flags="--headless --no-sandbox" --only-categories=performance,accessibility --form-factor=mobile --screenEmulation.mobile
npx lighthouse http://127.0.0.1:4173/browse --output json --chrome-flags="--headless --no-sandbox" --only-categories=performance,accessibility --form-factor=mobile --screenEmulation.mobile
```

| Page | Performance | Accessibility |
|---|---|---|
| Home (`/`) | 100 | 100 |
| Post a ride (`/post`) | 100 | 100 |
| Browse (`/browse`) | 100 | 100 |

Well past `docs/BUILD_PLAN.md`'s targets (accessibility >= 95, performance
>= 90 on mobile). Worth reading these numbers for what they are, not more:
this is a small, dependency-light SPA served from `localhost` with no real
network latency, CDN, or concurrent load -- a real, unthrottled production
deploy (Phase 5) is a meaningfully different measurement, and belongs here
as its own dated entry once it exists.

## Phase 3: live matching across several replicas

**2026-12-21**, backend suite, run locally in the sandbox (Python 3.13.18,
local Postgres 16), after adding `app/notify.py`, `app/live_matching.py`,
`app/matcher_main.py`, and `tests/test_live_matching_replicas.py`/
`tests/test_notify.py`:

```
cd backend && pytest --cov=app --cov-report=term-missing
```

- 252 passed, 0 failed (247 pre-Phase-3 + 5 new: 3 in `test_notify.py`, 2 in
  `test_live_matching_replicas.py`) -- 96% statement coverage overall (1019
  statements, 39 missed); the three new modules are at 83% (`live_matching.py`),
  71% (`matcher_main.py`), 97% (`notify.py`) -- the uncovered lines are each
  module's own outer reconnect-after-a-dropped-listener branch, which the
  test suite doesn't fault-inject a real connection drop to exercise.

```
cd backend && ruff check . && ruff format --check .
```

- Both clean.

**2026-12-21**, the actual multi-replica acceptance check, run for real
against Docker (not just `tests/test_live_matching_replicas.py`'s
in-process simulation of it) -- `dockerd` started directly in this
sandbox the same way Phase 2's own verification did. Built the backend
image once (with the sandbox's own CA bundle injected into a throwaway
*copy* of `backend/Dockerfile`, same approach and same reasoning as Phase
2's own verification note below the Phase 2 entry in `TASKS.md` -- never
in the committed Dockerfile), then ran one real `postgres:16-alpine`
container, one real `matcher` container, and two real `api` containers
(ports 18001/18002) on one Docker network, migrated with `alembic upgrade
head`, and drove it with two small async scripts (httpx + websockets,
kept in this run's scratchpad, not committed):

- A rider's `POST /requests` to the container on port 18001 and a second
  rider's to the one on port 18002, each with its own `/matches` WebSocket
  connection to its own container -- both connections received the same
  match (`request_ids` naming both riders), proving the cross-container
  NOTIFY fan-out actually works over real Docker networking, not just
  inside one pytest process.
- The restart case: stopped the `matcher` container, posted both riders'
  requests (so neither NOTIFY in `app.notify.NEW_REQUEST_CHANNEL` had
  anything listening), started a fresh `matcher` container, and confirmed
  its startup reconciliation sweep still found and matched both -- both
  WebSocket connections received the match within the same test run.

Not run here: the acceptance criterion's own Playwright subset against
this exact multi-container compose stack (`docker-compose.yml`'s `web`
service was not part of this verification, only `postgres`/`migrate`/
`matcher`/`api`) and the `docker.yml` CI workflow's Trivy scan (no general
internet access from a build container in this sandbox, same limitation
Phase 2's own verification note already describes). Needs you: watch the
first `docker` CI run on this PR to confirm the `matcher` image (same
image as `api`, just a different `command:` in compose -- no second
Dockerfile) scans clean the same way `api`'s already does.

## Phase 4: Kubernetes

**2026-12-21**, static validation only -- no live cluster came up in this
sandbox (see TASKS.md #90's own note: `kind`'s node runs a second,
nested container runtime inside this sandbox's own Docker, and that
nested `runc` reliably failed to start the control plane's containers
here -- a sandbox limitation, not something about the manifests):

```
kubectl kustomize k8s/base
kubectl kustomize k8s/overlays/local
```

- Both build cleanly. The local overlay renders exactly 16 resources:
  1 `Namespace`, 1 `ConfigMap`, 1 `Secret` (from the overlay's
  `secretGenerator`), 4 `Service`s (`api`, `web`, `postgres`,
  `postgres-headless`), 3 `Deployment`s (`api`, `matcher`, `web`), 1
  `StatefulSet` (`postgres`), 2 `PodDisruptionBudget`s (`api`,
  `matcher`), 1 `HorizontalPodAutoscaler` (`api`), 1 `Job` (`migrate`),
  1 `Ingress`. Every container's `image:` tag is rewritten to `:local`
  and every container gets `imagePullPolicy: Never` (checked directly in
  the rendered YAML, not just assumed from the kustomization files).

```
cd backend && pytest
```

- 252 passed, 0 failed -- unchanged from Phase 3 (this phase makes no
  backend code changes at all; `git diff backend/` on this branch is
  empty).

```
cd backend && ruff check .
```

- Clean. (`ruff format --check .` flags one pre-existing, unrelated file
  on a fresh dependency install here -- see `docs/KNOWN_ISSUES.md`; not
  something this phase touched or caused.)

```
cd frontend && npm run lint && npm run typecheck && npm run test -- --run && npm run build
```

- All pass -- `oxlint` clean (one pre-existing warning, unrelated), 33
  Vitest tests passed, `tsc -b` clean, `vite build` succeeded. Also
  unchanged from Phase 1/3: this phase adds no frontend code.

**Not run here, and why it matters:** the actual kind cluster, the
`k8s.yml` CI workflow's full sequence (cluster create, image build/load,
ingress-nginx install, overlay apply, migration Job wait, rollout waits,
the HTTP smoke test, the Playwright subset through the Ingress), and a
fresh Docker image build (Docker Hub started rate-limiting pulls --
`429 Too Many Requests` -- after the repeated kind attempts in this same
run; the Dockerfiles are unchanged from Phase 2/3, which already verified
them for real). This task's own acceptance criterion ("the kind job is
green in CI") genuinely depends on the first real `k8s` GitHub Actions
run on this PR, not on anything measured here. Needs you: watch that run.
