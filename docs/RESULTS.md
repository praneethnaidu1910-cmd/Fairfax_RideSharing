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
