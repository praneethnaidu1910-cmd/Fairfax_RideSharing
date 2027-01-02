# Learning guide: how this project was built

My study notes on the project, from the first idea to nine build phases
(August 12, 2026 to January 1, 2027). Each stage says what happened, the
software engineering ideas behind it, and where to look. It assumes no
background.

How to study it: read one stage, open the files it names, then explain the
stage out loud without looking.

---

## Stage 1: deciding what to build

**What happened.** About 1,000 people coordinate rides in a WhatsApp group,
and nobody can find a match among hundreds of messages. The first version was
kept deliberately small: one endpoint, about 18 fake drivers, real distance
maths, tests. No logins, payments, notifications or database.

**Ideas**

- **Requirements** say what the software must do. **Scope** is the boundary
  around what you will build. Deciding what not to build is a skill.
- **MVP** (minimum viable product): the smallest version that proves the idea.
- **Non-goals**: things you choose not to do, written down so nobody drifts
  into them.
- **Clarify before building.** The repo already planned matching riders with
  other riders (pooling). The first request was rider-to-driver (dispatch).
  Those are different problems. Dispatch was built as a separate first step.

**Look at:** `SCOPE.md`

## Stage 2: the first working feature

**What happened.** A skeleton with a fake answer, then real logic, then tests,
then docs, each as its own commit.

**Ideas**

- **Project structure.** Code in `backend/app/`, tests in `backend/tests/`.
- **Virtual environment** (`.venv`): a private set of libraries for one
  project. `requirements.txt` lists them so anyone can recreate it.
- **API, HTTP, JSON.** An API lets programs talk. JSON is the text format for
  the data. **Status codes**: 200 worked, 404 not found, 422 bad input, 429
  too many requests.
- **FastAPI** turns Python functions into endpoints. **Pydantic** checks
  incoming data against a declared shape.
- **Walking skeleton**: wire everything end to end with a fake answer first.
- **Haversine formula**: distance between two points on a sphere. Flat x/y
  maths is wrong because a degree of longitude shrinks away from the equator.
- **Filter, then rank**: drop busy drivers, then pick the nearest.
- **Tests**: a *unit test* checks one function; an *API test* checks a whole
  endpoint; `monkeypatch` swaps part of the program for the test.

**Look at:** `backend/app/dispatch/`, `backend/tests/`

## Stage 3: Git and GitHub

**Ideas**

- A **commit** is a snapshot with a message and a **hash** (a fingerprint of
  its content). A **branch** is a separate line of work. `main` is the default.
- A **remote** (`origin`) is the copy on GitHub. **Push** uploads, **fetch**
  downloads.
- **Secrets never go in chat or in code.** A personal access token is a
  password for programs. A credential manager stores the login instead.
- `.gitignore` lists files Git must not track.
- **Line endings**: Windows and Linux end lines differently (CRLF vs LF). It
  looks harmless until an automated text edit silently fails to match.

## Stage 4: changing the vision

**What happened.** The project became a real product idea. Real messages from
the group showed things a description would not: people repost nightly, bump
with "still looking", post home addresses, or just write "need ride".

**Ideas**

- **Study real usage before designing.**
- **Structured input beats parsing free text.** A form avoids guessing what
  "IAD 9ish" means.
- **Privacy by design**: build protection into the system. Show a coarse area
  and a fuzzy time until two people match, then reveal details to those two.
- **PII** (personally identifiable information): phone numbers, addresses.
  Keep real ones out of code, docs and chats.
- **Trade-offs**: a web app was chosen over a WhatsApp bot for cost and
  control over what is visible.
- **Non-code risks**: whether cost-splitting rides is legal in Virginia is
  still an open question.
- **Acceptance criteria**: a checkable statement of when a task is done.
- **Compared with Uber**: same H3 map cells, but Uber uses real road travel
  times and optimizes many requests together.

**Look at:** `SCOPE.md`, `TASKS.md`, `docs/MATCHING_ALGORITHM.md`

## Stage 5: the matching engine

1. **Data model** (`schemas.py`): a request is one-off or recurring (a
   **discriminated union**), with a status and a hidden contact.
2. **Bucketing** (`matching/bucketing.py`): **H3** divides the map into
   hexagons; each request is only compared with nearby ones. This is a hash
   lookup: go straight to the shelf instead of searching the library.
3. **Big-O**: comparing everyone with everyone is O(n²). For 1,000 requests
   that is about half a million pairs, and it grows with the square.
4. **Scoring** (`matching/scoring.py`): closeness 40%, direction 35%, time
   overlap 25%. Direction uses compass bearing. Seat capacity is a **hard
   filter**, not a score.
5. **Recurring requests** are expanded into dated trips before scoring.
6. **Assignment** (`matching/engine.py`): a **greedy algorithm** takes the best
   pair, locks it, repeats. Simple and fast, not always optimal. Pairs only.
7. **Incremental matching** with `asyncio.Queue`: when a request arrives, only
   its neighborhood is re-scored.
8. **Pub/sub**: announce an event and let subscribers react.

## Stage 6: from engine to application

- **Privacy in code** (`privacy.py`), with tests that exact locations never
  appear in public responses.
- **Reveal**: your own request id acts as proof you may see your match. A
  deliberate shortcut; real login would replace it.
- **WebSocket** (`/matches`): the line stays open so the server can push "you
  matched".
- **Simulator** (`backend/simulate.py`): replays fake traffic at a running
  server.
- **Database**: memory is lost on restart. **Postgres** stores data,
  **SQLAlchemy** (an **ORM**) maps it to Python objects, **Alembic
  migrations** version the table layout. A **connection pool** reuses
  connections.
- **Geocoding**: turning "GMU" into coordinates with Nominatim. Its usage
  policy sets a rate limit.
- **Mocks**: tests pretend to be the outside service. A mock proves your
  logic, not that the real service behaves.
- **Lifecycle**: expiry, cancel, abuse reports, anonymizing old data after 30
  days (needs an outside scheduler).
- **Health check**: can the service actually do its job? **CORS**: which
  websites may call your API from a browser.

## Stage 7: scheduled automation

**What happened.** Two scheduled Claude Code runs build on a schedule, morning
and evening.

**Ideas**

- **Cron** schedules run in **UTC** and ignore daylight saving, so the local
  run time shifts by an hour twice a year.
- **Work on a branch, review, then merge.** The safety net.
- **Small commit budget** so each change is readable.
- **Least privilege**: give a tool only the access it needs. The first run
  failed with a 403 because GitHub access was read-only.
- **Sandbox limits**: the cloud machine could not reach most of the internet.
  "It works here" is not proof.
- **Never mark unverified work done.**
- A commit cannot contain its own hash, because changing the content changes
  the hash.

## Stage 8: hardening, and when a list runs out

**What happened.** After the planned features, the scheduled runs spent weeks
adding bug fixes.

**Ideas**

- **Race condition**: two things at once give a wrong result, such as a cancel
  being undone by a simultaneous match.
- **Input validation**: never trust outside data.
- **XSS**: someone's text running as code in another person's browser.
- **Resource leak**: something held and never released.
- **Blocking the event loop**: one slow call freezes everyone.
- **Flaky tests** pass or fail without a code change. A hard-coded future date
  in a test fails once that date passes.
- **Diminishing returns**: many small fixes are not the same as progress
  toward users. Count outcomes, not tasks.

## Stage 9: the first big integration

**What happened.** 88 commits had piled up off `main`.

**Ideas**

- **Merge conflict**: both sides changed the same lines and Git asks a person.
- **Pull request**: a proposal to merge, with the changes on show. **Stacked**
  pull requests split one huge review into ordered slices.
- **Merge commit** keeps every commit. **Squash** flattens them into one new
  commit. **Rebase** replays them on a new base.
- **Author vs committer.** GitHub's contribution graph uses the **author**
  email and date, and counts only the default branch.
- **Rewriting history** gives commits new hashes. If you must, back up first
  and use `--force-with-lease`, which refuses to overwrite work you have not
  seen.

## Stage 10: the build plan, phases 0 to 8

The plan is in `docs/BUILD_PLAN.md`. Measured numbers, with the commands that
produced them, are in `docs/RESULTS.md`.

### Phase 0: continuous integration

**CI** runs checks automatically on every pull request. **Linting** catches
likely mistakes, **formatting** settles style, **coverage** shows which lines
tests execute, and **secret scanning** looks for committed passwords. A
**pinned version** stops a tool update from breaking CI overnight.

Look at `.github/workflows/backend.yml`.

### Phase 1: React and TypeScript frontend

**React** builds pages from reusable components. **TypeScript** adds types so
mistakes show before running. A **SPA** (single-page app) loads once and then
fetches data. **Playwright** drives a real browser (**end-to-end tests**).
**Accessibility** means keyboard and screen-reader users can use it.
**Lighthouse** scores a page; it gave 100 for performance and accessibility on
three pages, measured locally, so it says nothing about a real network.

Look at `frontend/src/pages/`.

### Phase 2: containers

A **container** packages an app with what it needs. An **image** is the
template. A **multi-stage build** keeps build tools out of the final image.
Running as a **non-root** user limits damage. **Docker Compose** starts
several containers together. **Trivy** scans images for known
vulnerabilities.

Look at `backend/Dockerfile`, `docker-compose.yml`.

### Phase 3: several copies of the server

Matching lived in one process's memory. With two copies, riders on different
copies could never meet. The fix is one **matcher** worker and several
**stateless** API copies that talk through Postgres **LISTEN/NOTIFY**. Because
a notification can be lost, a **reconciliation** sweep re-checks the database.

Look at `docs/ARCHITECTURE.md`, `backend/app/matcher_main.py`, `notify.py`.

### Phase 4: Kubernetes

Kubernetes keeps containers running. A **Deployment** manages copies, a
**Service** gives them a stable address, an **Ingress** lets traffic in, a
**StatefulSet** suits databases, and an **autoscaler** adds copies under load.
**kind** runs a small cluster for testing. The build sandbox could not start
one, so the manifests were only checked statically there.

Look at `k8s/`.

### Phase 5: infrastructure as code

**Terraform** describes cloud resources in files: a network (**VPC**), image
registry (**ECR**), database (**RDS**), container service (**ECS Fargate**),
load balancer (**ALB**), file hosting and CDN (**S3**, **CloudFront**), alarms
and a budget. **IAM** controls permissions. **OIDC** lets GitHub sign in to
AWS without a stored key. None of it has been applied to a real account.

Look at `infra/terraform/`.

### Phase 6: continuous delivery

A merge to `main` builds, migrates the database, deploys and runs a **smoke
test** (a quick "is it alive?"). The workflow skips itself until the AWS
settings exist. **Dependabot** proposes dependency updates.

Look at `.github/workflows/deploy.yml`.

### Phase 7: production hardening

- **Liveness** (`/healthz`: is it running?) and **readiness** (`/readyz`: can
  it serve, database included?) are different questions.
- **Structured logs** with a **request id** let you follow one request.
- **Security headers** tell browsers what to refuse.
- **Caching** geocode results avoids repeating slow calls.
- **Rate limiting** caps requests per IP, stored in Postgres so all copies
  share one count.
- **Load testing** with Locust: 40 simulated users for 90 seconds made 1,607
  requests with no failures. **p95** is the time 95% of requests beat: 9 ms
  for browsing, 35 ms for posting. This ran against one local server, not a
  real deployment.
- A **runbook** says how to deploy, roll back and read logs.

### Phase 8: portfolio polish

README badges, an architecture diagram and a tech stack list. A live link and
screenshots are still missing.

## Stage 11: what is not done

- No AWS account, so nothing is deployed and there are no real users.
- Known problem: in the AWS design the frontend is likely unable to reach the
  API (`docs/KNOWN_ISSUES.md`). It needs fixing before a first deployment.
- Behind Kubernetes, the rate limit would treat all visitors as one.
- The load test has not run against a deployed system.
- The legal question is open.

Writing known problems down is part of the work.

---

## Explaining this project

- Start with the problem and the design decisions: privacy by design,
  structured input, H3 bucketing, the greedy trade-off.
- Be straightforward that AI-assisted scheduled runs wrote much of the code,
  and that I set the scope and reviewed it.
- Say what is not done. "Written but never applied" is different from
  "deployed".
- Know stages 5 and 6 and phase 3 well enough to draw them.

## Reading order in the code

`schemas.py` → `matching/bucketing.py` → `matching/scoring.py` →
`matching/engine.py` → `privacy.py` → `router.py` → `store.py` → `notify.py` →
the tests beside each.

## Exercises

1. Change a scoring weight. Predict which test fails, then run the tests.
2. Draw which H3 cells two nearby requests fall in.
3. Write one test for a case nobody covered.
4. Explain why two API copies need LISTEN/NOTIFY.
