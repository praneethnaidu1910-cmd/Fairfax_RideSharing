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

## `ruff format --check` flags `backend/app/main.py` on a fresh install, unrelated to this phase's own changes (noticed doing Phase 4, TASKS.md #90; resolved 2026-12-29 evening, TASKS.md #93)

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
same way.

The drift grew while this stayed open: the morning run's geocode-cache
commit added `tests/test_geocode_cache.py`, and by the time this run
checked, 0.16.9's formatter wanted to collapse one of its multi-line
`text(...)` calls too -- so `ruff format --check .` was about to fail in
CI, not just read oddly on a fresh machine. Fixed for real: pinned
`ruff==0.16.9` in `requirements-dev.txt` (the version this sandbox had
already verified every other Phase 5/6/7 commit's backend tests against)
and ran `ruff format .` once against that pinned version to bring
`main.py` and `test_geocode_cache.py` in line with it. `ruff check .` and
`ruff format --check .` are both clean now; 273 tests still pass.

## The AWS frontend build likely can't reach the API at all (noticed writing Phase 7's frontend security headers, TASKS.md #93)

`.github/workflows/deploy.yml`'s `deploy-frontend` job runs `npm run
build` with no `VITE_API_BASE_URL` set, so `frontend/src/api/client.ts`'s
`API_BASE_URL` stays `''` -- every `fetch`/WebSocket call the built app
makes is a same-origin relative path (`/requests`, `/geocode`,
`/matches`), the same way `frontend/nginx.conf`'s comment already
describes for the compose/k8s path, where that's correct: one nginx
container reverse-proxies those paths to the real `api` service, so the
browser really does only ever talk to one origin.

But in AWS (Phase 5), the built frontend is served straight from S3 via
CloudFront (`infra/terraform/modules/frontend`) -- that distribution has
exactly one origin (the S3 bucket; confirmed by reading
`modules/frontend/main.tf`, there's no second `origin`/
`ordered_cache_behavior` routing `/requests`, `/geocode`, or `/matches`
to the ALB) and the API lives on a *different* origin entirely
(`modules/alb`'s own ALB DNS name/domain). A same-origin relative fetch
from a page served by CloudFront has nowhere to go but back to
CloudFront itself, which has no backend behind those paths -- as far as
I can tell from reading the Terraform, a real deployment's Post/Browse/
My request pages would all fail to reach the API, not just geocode.

Not fixing it now: I noticed this while deciding what `connect-src` the
new frontend CSP needs (today's actual code only ever calls same-origin,
so `'self'` is the right policy for what's actually shipped -- this
doesn't make that choice wrong, it just means the thing it's describing
may not work yet in AWS), and closing the gap for real is a design
choice between two different shapes, not a one-line fix: give
CloudFront a second, path-routed origin pointing at the ALB (keeps
everything same-origin, so the CSP/cookie story stays simple, but adds
real `ordered_cache_behavior` blocks and makes CloudFront a dependency
for every API call, not just static assets), or set
`VITE_API_BASE_URL` at build time to the ALB's real domain and let the
browser call it cross-origin (`app/main.py`'s existing CORS middleware
would need the CloudFront domain in `ALLOWED_ORIGINS`, and `connect-src`
would need to list the ALB host too). This can't be verified end-to-end
in this sandbox either way -- there's no real AWS account yet (task 91's
own "Needs you" list) -- so it's a design call for a real run against a
real `apply`, not something to guess at here.

## Per-IP rate limiting collapses to one shared bucket behind Kubernetes' Ingress (TASKS.md #93)

`backend/app/rate_limit.py`'s `get_client_ip()` bills a hit against
`X-Forwarded-For`'s *last* entry, which is correct and spoof-resistant
for the two deployments with exactly one real proxy hop in front of
`api`: the ALB in Phase 5's AWS path (`infra/terraform/modules/alb`,
which always appends the address it actually observed as the last
entry, never the first), and Docker Compose's `frontend/nginx.conf`
(same reasoning, now that it sets `X-Forwarded-For` via
`$proxy_add_x_forwarded_for`).

Kubernetes (Phase 4) has *two* hops in that same path --
`k8s/base/ingress.yaml` routes everything to the `web` Service first,
and `web`'s nginx (the same `frontend/nginx.conf`) proxies on to `api`
from there. ingress-nginx sets the real visitor's IP as the first entry;
`web`'s own append then adds a second, later entry -- `web`'s own pod
IP, not the real visitor. Taking the last entry there picks up `web`'s
pod, so every real visitor behind one Ingress collapses onto one shared
rate-limit bucket instead of getting their own.

Not fixing it now: the real fix is a configurable "how many trusted
proxy hops are in front of me" setting (0 for a bare `uvicorn`, 1 for
Compose/AWS, 2 for this k8s path), which is a real per-deployment
decision, not a bug to guess the right number for blindly -- and Phase
5's AWS path is the one this project is actually aimed at going live on
(TASKS.md #91's own "going with Option A... the stronger resume piece"),
with k8s as a portfolio/demo deployment rather than where real multi-
visitor traffic is expected to land. Worth revisiting if that changes.
