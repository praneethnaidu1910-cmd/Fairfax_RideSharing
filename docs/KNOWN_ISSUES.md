# Known issues

Things I noticed but decided not to fix on the spot, per TASKS.md's rule
against self-assigned bug hunts: noted here instead, unless they break the
current phase or turn a test red.

## ruff's default rule set (resolved 2026-12-16)

`docs/BUILD_PLAN.md`'s Phase 0 asks for "ruff (lint and format check)." I
wired up `ruff check` in CI (`backend/pyproject.toml` pins a conservative
`select = ["E4", "E7", "E9", "F"]` -- pyflakes plus the pycodestyle error
codes -- specifically so adding lint to an existing codebase doesn't also
silently pull in style rules).

`ruff format --check` was deferred on 2026-12-15 because running it for
real touched ~33 files and ~930 lines, too big to fold silently into that
run's hygiene commit. Ran it for real on 2026-12-16 as its own commit
(mechanical -- line wraps, trailing commas, no behavior change), confirmed
all 264 tests still pass, and added `ruff format --check` to CI and to
`make lint`.

Also flagged while running the wider rule set once to see what it'd find
(not acted on, same reasoning): `DTZ003` (`datetime.utcnow()` used
throughout the backend instead of a timezone-aware call) and `BLE001` (one
bare `except Exception` in `app/main.py`'s `/readyz`-equivalent health
check). Both are pre-existing, neither breaks a test, and the datetime one
in particular touches enough call sites that it's a real review item, not
a drive-by fix.

## Frontend error states take ~30s to appear on a real failure (noticed building My request, TASKS.md #87)

`src/main.tsx` creates its one `QueryClient` with no `defaultOptions`
override, so every `useQuery` in the app (Browse's open-requests list, My
request's own status poll, Post a ride's geocode lookups) uses TanStack
Query's own defaults: 3 retries, exponential backoff up to 30s between
attempts, even for a 404 that's never going to succeed on retry. Confirmed
real, not just read off the docs, with a live headless-Chromium run
against this sandbox's real backend: opening `/mine/<an unknown id>`
showed "Loading your request…" for about 30 seconds before the real
"request not found / Try again" error state ever appeared -- correct, just
slow. Every page's own Vitest suite sets `retry: false` on its test
`QueryClient` specifically so this doesn't make the test suite itself
slow, which is also why nothing caught this already.

Not fixing it now: this is a one-line, app-wide `QueryClient` default
(`retry: (count, error) => !(error instanceof ApiError) || error.status >= 500`
-- retry a transient/server error, not a 404/409 -- is the obvious fix),
but it affects every page already built, not just this one, so it's a
cross-cutting call rather than something to fold into one page's commit.
Worth doing before Phase 1 is actually done.

## `ruff format --check` flags `backend/app/main.py` on a fresh install, unrelated to this phase's own changes (noticed doing Phase 4, TASKS.md #90)

Found while re-verifying `cd backend && pytest`/`ruff` still pass before
this phase's own commit, on a branch where `backend/` has no diff at all
(confirmed with `git diff backend/app/main.py` -- empty). `ruff check .`
is clean; `ruff format --check .` wants to add a blank line before
`main.py`'s `@asynccontextmanager`-decorated `lifespan()`, right after
its own docstring/comment block. `requirements-dev.txt` pins `ruff` with
no version (just `ruff`), so this sandbox installed 0.16.9 today; Phase
3's own last verification of this exact file apparently ran against an
older ruff whose formatter didn't want that blank line. Not a real
formatting regression in the file -- a formatter-version drift the next
`pip install -r requirements-dev.txt` anywhere (CI included) will hit the
same way. Not fixing it here: it's unrelated to Phase 4 (Kubernetes,
infra-only), and a one-line reformat of `app/main.py` deserves its own
small commit, not a drive-by inside an infra PR. Pinning `ruff` in
`requirements-dev.txt` would stop this from silently drifting again and
is probably the better fix than just running `ruff format` once.
