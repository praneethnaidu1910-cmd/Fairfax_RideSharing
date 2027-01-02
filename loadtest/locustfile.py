"""Load test for docs/BUILD_PLAN.md's Phase 7 bullet: "request creation,
browsing, and N concurrent WebSocket clients" against a real deployment,
with p50/p95 latency, error rate and concurrency reached recorded in
docs/RESULTS.md.

Run it with Locust (`pip install -r loadtest/requirements.txt`), against
staging once one exists:

    locust -f loadtest/locustfile.py --host https://<alb-or-staging-url>

Or headless, for a fixed run `docs/RESULTS.md` can quote exactly:

    locust -f loadtest/locustfile.py --host <url> --headless \
        --users 50 --spawn-rate 5 --run-time 2m \
        --csv loadtest/results/run1

See loadtest/README.md for what this does and does not cover, and why
the numbers in docs/RESULTS.md so far are a local sandbox dry run, not
the real staging run this task's acceptance line needs.

Two user classes, weighted like real traffic (SCOPE.md: far more people
browse/watch than post on any given minute):

- BrowseUser: GET /requests (the public list) on a loop -- read-only
  traffic, no state of its own.
- RiderUser: the actual flow a poster goes through -- POST /requests,
  then open the /matches WebSocket and register for that request's own
  id, same as frontend/src's real client does (api/client.ts's
  postRequest() followed by useMatchSocket()'s registration message).
  Timed separately from the HTTP requests below, using Locust's manual
  event-firing API (http://docs.locust.io/en/stable/testing-other-
  systems.html) -- a WebSocket isn't a request/response HttpUser already
  times for you.

Coordinates are jittered around five real Fairfax/Northern-Virginia
commute hubs (George Mason, Vienna Metro, Tysons, Reston Town Center,
Dunn Loring -- the same hubs backend/app/dispatch/sample_drivers.py
already uses) rather than drawn uniformly over the whole viewbox, so a
meaningful fraction of riders actually share a plausible route and
departure window and can really match each other -- the same reason
the matching engine exists, not just valid-looking noise that never
overlaps.
"""

import json
import random
import string
import time
from datetime import datetime, timedelta
from urllib.parse import urlparse

from locust import HttpUser, between, task
from websocket import create_connection

# (name, lat, lng) -- backend/app/dispatch/sample_drivers.py's own points.
HUBS = [
    ("gmu", 38.8462, -77.3064),
    ("vienna_metro", 38.8809, -77.2666),
    ("tysons", 38.9182, -77.2311),
    ("reston_town_center", 38.9586, -77.3570),
    ("dunn_loring", 38.8787, -77.2277),
]

# A handful of real commute pairs (both directions), not every hub against
# every other one -- riders on an actual shared route are what's worth
# simulating, not an arbitrary combination that's realistic for no one.
ROUTES = [
    ("gmu", "vienna_metro"),
    ("vienna_metro", "gmu"),
    ("reston_town_center", "tysons"),
    ("tysons", "reston_town_center"),
    ("dunn_loring", "tysons"),
    ("tysons", "dunn_loring"),
]

# Degrees of jitter around a hub -- small enough to stay within the
# matching engine's close-enough-to-share-a-pickup radius
# (docs/MATCHING_ALGORITHM.md), big enough that two riders at the same
# hub aren't posting the literal same point.
JITTER_DEGREES = 0.01


def _hub(name: str) -> tuple[float, float]:
    for hub_name, lat, lng in HUBS:
        if hub_name == name:
            return lat, lng
    raise KeyError(name)


def _jittered(lat: float, lng: float) -> dict:
    return {
        "lat": lat + random.uniform(-JITTER_DEGREES, JITTER_DEGREES),
        "lng": lng + random.uniform(-JITTER_DEGREES, JITTER_DEGREES),
    }


def _random_suffix(length: int = 8) -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=length))


def _random_schedule() -> dict:
    """A one-off window starting soon (so this run's own riders actually
    overlap each other in time) or a recurring weekday pattern -- the same
    two shapes backend/app/schemas.py's OneOffSchedule/RecurringSchedule
    accept, picked the way a real mixed rider population would split."""
    if random.random() < 0.7:
        start = datetime.utcnow() + timedelta(minutes=random.randint(2, 20))
        window = timedelta(minutes=random.randint(30, 60))
        return {
            "earliest_departure": start.isoformat(),
            "latest_departure": (start + window).isoformat(),
        }
    weekdays = sorted(random.sample(range(5), k=random.randint(1, 3)))  # Mon-Fri
    start_hour = random.choice([7, 8, 9, 16, 17, 18])
    return {
        "weekdays": weekdays,
        "earliest_departure_time": f"{start_hour:02d}:00:00",
        "latest_departure_time": f"{start_hour + 1:02d}:00:00",
    }


def _websocket_url(http_host: str) -> str:
    parsed = urlparse(http_host)
    scheme = "wss" if parsed.scheme == "https" else "ws"
    return f"{scheme}://{parsed.netloc}/matches"


class BrowseUser(HttpUser):
    """Read-only traffic: someone watching /browse without posting anything
    this visit -- the common case SCOPE.md describes (far more lurkers
    than posters on any given minute)."""

    weight = 5
    wait_time = between(1, 3)

    @task
    def browse_requests(self) -> None:
        self.client.get("/requests", name="GET /requests")


class RiderUser(HttpUser):
    """Posts a request, then watches /matches for it -- the actual flow
    frontend/src/pages/NewRequest + MyRequest's real client code goes
    through, just synthetic data instead of a real rider's."""

    weight = 1
    wait_time = between(3, 8)

    @task
    def post_and_watch_for_match(self) -> None:
        pickup_name, dropoff_name = random.choice(ROUTES)
        pickup_lat, pickup_lng = _hub(pickup_name)
        dropoff_lat, dropoff_lng = _hub(dropoff_name)
        payload = {
            "rider_id": f"loadtest-{_random_suffix()}",
            "origin": _jittered(pickup_lat, pickup_lng),
            "destination": _jittered(dropoff_lat, dropoff_lng),
            "schedule": _random_schedule(),
            "seats_needed": 1,
            "contact": f"loadtest-{_random_suffix()}@example.invalid",
        }
        with self.client.post(
            "/requests", json=payload, name="POST /requests", catch_response=True
        ) as response:
            if response.status_code != 201:
                response.failure(f"unexpected status {response.status_code}")
                return
            request_id = response.json()["id"]

        self._watch_for_match(request_id)

    def _watch_for_match(self, request_id: str, timeout_seconds: float = 8.0) -> None:
        """Opens /matches, registers for request_id, and waits up to
        timeout_seconds for a MatchGroup naming it -- same registration
        protocol as backend/app/router.py's stream_matches(). A timeout
        here just means this particular synthetic rider didn't match
        within the window (plenty of real posts never do, same as a
        real deployment), so it is not fired as a Locust failure; only a
        connection error is. Matches actually found are fired as their
        own named sample, separate from the HTTP requests above, so
        docs/RESULTS.md's p50/p95 for "time to match" isn't mixed in
        with plain page-load latency.
        """
        start = time.monotonic()
        try:
            ws = create_connection(
                _websocket_url(self.host), timeout=timeout_seconds
            )
        except Exception as exc:
            self.environment.events.request.fire(
                request_type="WS",
                name="/matches connect",
                response_time=(time.monotonic() - start) * 1000,
                response_length=0,
                exception=exc,
            )
            return

        try:
            ws.send(json.dumps({"request_id": request_id}))
            ws.settimeout(timeout_seconds)
            raw = ws.recv()
        except Exception:
            # Most common case by far: nobody matched this rider within
            # the window, so recv() times out -- not a failure of the
            # system under test, just "no match yet," same as a real
            # rider's page quietly staying on "waiting for a match."
            return
        finally:
            try:
                ws.close()
            except Exception:
                pass

        elapsed_ms = (time.monotonic() - start) * 1000
        self.environment.events.request.fire(
            request_type="WS",
            name="/matches: match received",
            response_time=elapsed_ms,
            response_length=len(raw),
            exception=None,
        )
