# Load test (TASKS.md #93, docs/BUILD_PLAN.md Phase 7)

A [Locust](https://locust.io/) script that exercises the three things
BUILD_PLAN.md's Phase 7 bullet asks for against a real deployment:
request creation, browsing, and N concurrent WebSocket clients watching
`/matches`. See `locustfile.py`'s own docstring for exactly what each
user class does and why.

## Running it for real

This task's acceptance line ("the load-test numbers are recorded and no
endpoint returns 5xx at the tested load") means against **staging** --
the real ALB/CloudFront URL Phase 5/6 stand up once the AWS account
exists (task 91/92's "Needs you" lists). That hasn't happened yet, so
the numbers in `docs/RESULTS.md`'s Phase 7 entry so far are a **local
sandbox dry run** against a single backend instance on this machine,
not that real run -- clearly labeled as such there. Whoever has a real
staging URL should run:

```bash
pip install -r loadtest/requirements.txt
locust -f loadtest/locustfile.py --host https://<staging-url> \
    --headless --users 50 --spawn-rate 5 --run-time 5m \
    --csv loadtest/results/staging-run1
```

then copy the actual numbers (p50/p95 latency, error rate, the
concurrency reached) into `docs/RESULTS.md`, with this exact command and
the date, replacing or appending to the dry-run entry -- never estimate
or round a number that wasn't measured.

## What the dry run does and doesn't cover

- It ran against one `uvicorn` process (`MATCHER_MODE=embedded`) backed
  by this sandbox's local Postgres, not the real multi-replica
  ECS/Kubernetes deployment -- so it says nothing about how the ALB,
  multiple `api` tasks, or the standalone `matcher` worker
  (`app/matcher_main.py`, Phase 3) behave under load, only that this
  backend's request-handling and matching logic itself hold up under
  concurrent HTTP and WebSocket traffic.
- Geocoding is deliberately not exercised here: `POST /requests` takes
  coordinates directly (same as the real frontend does once a place is
  already resolved), so this never calls `GET /geocode` and never
  touches the real Nominatim service -- running N concurrent calls
  against a free, rate-limited third party would itself violate the
  usage policy Phase 7's own geocode-cache bullet exists to respect.
- "N concurrent WebSocket clients" is simulated by `RiderUser`:
  everyone who opens `/matches` here posted a request of their own
  first, same as a real client. Nothing here opens a connection that
  registers for a request another part of the test is simultaneously
  posting against as an adversarial race -- that is
  `frontend/e2e/match-and-reveal.spec.ts`'s job, already covered in CI
  (`compose-e2e.yml`), not this load test's.
