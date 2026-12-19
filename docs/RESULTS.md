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
