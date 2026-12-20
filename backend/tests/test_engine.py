import asyncio
import contextlib
import threading
from datetime import date, datetime, time, timedelta

import pytest

from app.db import make_session_factory
from app.matching import engine as engine_module
from app.matching import scoring as scoring_module
from app.matching.engine import DEFAULT_VEHICLE_CAPACITY, MatchingEngine
from app.sample_data import SAMPLE_REQUESTS
from app.schemas import (
    Location,
    OneOffSchedule,
    RecurringSchedule,
    RequestStatus,
    RideRequest,
)
from app.store import RequestStore


class _FixedDate(date):
    """A real Thursday, pinned so
    test_on_new_request_matches_a_recurring_rider_against_next_weeks_one_off_occurrence
    doesn't depend on which real day the suite happens to run on."""

    @classmethod
    def today(cls) -> date:
        return cls(2026, 11, 19)


class _FixedDateTime(datetime):
    """datetime.utcnow()'s counterpart to _FixedDate.today() just above --
    pinned to the same Thursday, at a fixed hour well before the Monday
    window the test below builds from it, so is_expired()'s own `now`
    (read from the real wall clock via scoring.datetime.utcnow(), not from
    scoring.date) can't silently drift past that window and read the
    request as already expired out from under the test.

    Pinning only scoring.date (not scoring.datetime) looked like enough at
    first -- right up until the real wall clock actually caught up with
    the Monday this test computes from _FixedDate's own hardcoded
    Thursday. 2026-11-19 is a Thursday, so "next Monday" from it is always
    2026-11-23, a fixed calendar date this test never moves. For as long
    as the real date stayed before that, is_expired()'s real
    datetime.utcnow() read was always earlier than the window regardless
    of what scoring.date was patched to, so the gap was invisible.
    Confirmed this was real, not theoretical, not by constructing a
    scenario but by just running the existing suite for real on
    2026-11-23 -- on_new_request() came back with zero matches instead of
    one, because is_expired() saw a real `now` of 2026-11-23 against a
    one_off_rider window ending 2026-11-23T09:20, and whether that read as
    "already expired" depended on nothing but what time of day the suite
    happened to run, not on anything this test was actually supposed to be
    testing. Freezing scoring.datetime.utcnow() to the same Thursday
    morning this test's own narrative already describes closes that gap
    the same way _FixedDate closes it for scoring.date.today() -- the test
    no longer depends on either what day or what time of day it actually
    runs.
    """

    @classmethod
    def utcnow(cls) -> datetime:
        return cls(2026, 11, 19, 8, 0, 0)


def _sample_copy() -> list[RideRequest]:
    # match_batch() mutates .status in place -- copy so other test modules
    # importing the shared SAMPLE_REQUESTS list aren't affected.
    return [r.model_copy(deep=True) for r in SAMPLE_REQUESTS]


def _store_backed_request(rider_id: str, lat: float, lng: float) -> RideRequest:
    earliest = datetime.utcnow() + timedelta(hours=1)
    return RideRequest(
        rider_id=rider_id,
        origin=Location(lat=lat, lng=lng),
        destination=Location(lat=38.9757, lng=-77.6122),
        schedule=OneOffSchedule(
            earliest_departure=earliest,
            latest_departure=earliest + timedelta(minutes=30),
        ),
        seats_needed=1,
        contact="555-0199",
    )


def test_match_batch_matches_close_same_direction_pair():
    requests = _sample_copy()
    rider_1_id = requests[0].id  # Fairfax -> Aldie
    rider_7_id = requests[6].id  # ~0.5mi from rider-1's origin, same destination

    matches = MatchingEngine().match_batch(requests)

    matched_pairs = [set(m.request_ids) for m in matches]
    assert {rider_1_id, rider_7_id} in matched_pairs


def test_match_batch_updates_status_of_matched_requests_only():
    requests = _sample_copy()
    by_id = {r.id: r for r in requests}

    matches = MatchingEngine().match_batch(requests)

    matched_ids = {rid for m in matches for rid in m.request_ids}
    for request_id, request in by_id.items():
        expected = (
            RequestStatus.MATCHED if request_id in matched_ids else RequestStatus.OPEN
        )
        assert request.status == expected


def test_match_batch_match_reason_is_real_not_a_canned_string():
    # SCOPE.md MVP item 6: the engine has to actually state why a given
    # pair matched, not print the same sentence for every match.
    requests = _sample_copy()
    rider_1_id = requests[0].id
    rider_7_id = requests[6].id

    matches = MatchingEngine().match_batch(requests)

    match = next(m for m in matches if set(m.request_ids) == {rider_1_id, rider_7_id})
    assert "mi apart" in match.reason
    assert "min window overlap" in match.reason
    assert "capacity fits" in match.reason


def test_match_batch_produces_no_capacity_violations():
    requests = _sample_copy()
    by_id = {r.id: r for r in requests}

    matches = MatchingEngine().match_batch(requests)

    for match in matches:
        seats = sum(by_id[rid].seats_needed for rid in match.request_ids)
        assert seats <= DEFAULT_VEHICLE_CAPACITY


def test_match_batch_never_matches_a_large_group_request_alone():
    # rider-10 needs 4 seats -- exactly DEFAULT_VEHICLE_CAPACITY, so it
    # can't fit alongside anyone else's request and should stay unmatched.
    requests = _sample_copy()
    rider_10 = next(r for r in requests if r.seats_needed == 4)

    matches = MatchingEngine().match_batch(requests)

    matched_ids = {rid for m in matches for rid in m.request_ids}
    assert rider_10.id not in matched_ids
    assert rider_10.status == RequestStatus.OPEN


def test_match_batch_excludes_opposite_direction_pair():
    # Two points close enough to share a bucket, but request_b runs the
    # exact reverse of request_a -- docs/MATCHING_ALGORITHM.md's "opposite
    # direction" false-positive. Same time window and seats_needed=1 each,
    # so spatial/temporal/capacity all look perfect; only direction should
    # rule this out.
    now = datetime.utcnow()
    point_p = Location(lat=38.8462, lng=-77.3064)
    point_q = Location(lat=38.8480, lng=-77.3040)
    schedule = OneOffSchedule(
        earliest_departure=now, latest_departure=now + timedelta(minutes=30)
    )

    request_a = RideRequest(
        rider_id="a",
        origin=point_p,
        destination=point_q,
        schedule=schedule,
        contact="555-0300",
    )
    request_b = RideRequest(
        rider_id="b",
        origin=point_q,
        destination=point_p,
        schedule=schedule,
        contact="555-0301",
    )

    matches = MatchingEngine().match_batch([request_a, request_b])

    assert matches == []
    assert request_a.status == RequestStatus.OPEN
    assert request_b.status == RequestStatus.OPEN


def test_on_new_request_matches_a_precise_departure_time_inside_the_others_window():
    # scoring.temporal_score()'s own fix: a rider who posts a precise
    # departure "window" (latest == earliest -- OneOffSchedule's validator
    # allows this, e.g. typing the same value into both fields instead of
    # giving themselves flexibility) used to be unmatchable with *anyone*,
    # even an identical-route rider whose real window fully contains that
    # exact instant, because the old overlap math scored that pair's
    # temporal fit as 0.0 -- indistinguishable from two riders hours apart
    # -- and MIN_TEMPORAL_SCORE's hard cutoff then rejected it outright.
    # Confirmed this was real against the live engine before the fix: two
    # arrivals, same origin/destination, came back unmatched, both sitting
    # in the pool forever.
    point = Location(lat=38.8462, lng=-77.3064)
    destination = Location(lat=38.9757, lng=-77.6122)
    now = datetime.utcnow() + timedelta(hours=2)

    precise_rider = RideRequest(
        rider_id="precise",
        origin=point,
        destination=destination,
        schedule=OneOffSchedule(earliest_departure=now, latest_departure=now),
        contact="555-0320",
    )
    flexible_rider = RideRequest(
        rider_id="flexible",
        origin=point,
        destination=destination,
        schedule=OneOffSchedule(
            earliest_departure=now - timedelta(minutes=15),
            latest_departure=now + timedelta(minutes=15),
        ),
        contact="555-0321",
    )

    engine = MatchingEngine()
    assert engine.on_new_request(precise_rider) == []
    matches = engine.on_new_request(flexible_rider)

    assert len(matches) == 1
    assert set(matches[0].request_ids) == {precise_rider.id, flexible_rider.id}
    assert precise_rider.status == RequestStatus.MATCHED
    assert flexible_rider.status == RequestStatus.MATCHED


def test_match_batch_excludes_pair_with_no_window_overlap():
    # Same corridor, same direction, close origins -- spatial and
    # directional scores both look great -- but the two departure windows
    # are 13 hours apart on the same day, with zero overlap. Confirmed this
    # was real, not theoretical, before adding MIN_TEMPORAL_SCORE:
    # WEIGHT_SPATIAL + WEIGHT_DIRECTIONAL (0.75) alone was enough to win a
    # greedy match slot even with temporal_score() == 0.0, and the match's
    # own `reason` string literally read "0min window overlap" -- the same
    # kind of false positive MIN_DIRECTIONAL_SCORE already exists to catch
    # for direction, just never closed for time.
    point_p = Location(lat=38.8462, lng=-77.3064)
    point_q = Location(lat=38.8500, lng=-77.3100)
    destination = Location(lat=38.9757, lng=-77.6122)
    # Anchored to the real clock at test-run time (+2h, so neither window is
    # ever in the past, however briefly a slow CI host takes to reach these
    # asserts) rather than a hardcoded calendar date -- this test used to
    # pin both windows to a fixed "2026-12-01," which is exactly the kind of
    # wall-clock time bomb test 54's own fix already closed once elsewhere
    # in this file (test_on_new_request_matches_a_recurring_rider_against_
    # next_weeks_one_off_occurrence): is_expired() reads the real
    # datetime.utcnow(), not anything pinned here, so the moment the actual
    # date passed 2026-12-01, both requests would read as already-expired
    # and silently filtered out of match_batch()'s own open_requests list
    # before the no-overlap logic this test exists to exercise ever ran at
    # all -- this particular test's own asserts (matches == [],
    # status == OPEN) happen to hold either way, so it wouldn't have
    # actually gone red, just stopped testing what it says it tests.
    now = datetime.utcnow() + timedelta(hours=2)
    morning = OneOffSchedule(
        earliest_departure=now, latest_departure=now + timedelta(minutes=30)
    )
    evening = OneOffSchedule(
        earliest_departure=now + timedelta(hours=13),
        latest_departure=now + timedelta(hours=13, minutes=30),
    )

    request_a = RideRequest(
        rider_id="a",
        origin=point_p,
        destination=destination,
        schedule=morning,
        contact="555-0310",
    )
    request_b = RideRequest(
        rider_id="b",
        origin=point_q,
        destination=destination,
        schedule=evening,
        contact="555-0311",
    )

    matches = MatchingEngine().match_batch([request_a, request_b])

    assert matches == []
    assert request_a.status == RequestStatus.OPEN
    assert request_b.status == RequestStatus.OPEN


def test_on_new_request_does_not_match_a_candidate_with_no_window_overlap():
    # Incremental counterpart of the match_batch test above -- same
    # disjoint-window fixture, arriving one at a time the way real traffic
    # does, through on_new_request() instead of a single match_batch() call.
    #
    # This one used to hardcode both windows to a fixed "2026-12-01," the
    # same wall-clock time bomb the sibling test above just got fixed for --
    # except *this* test's own final assert (`request_b in
    # engine._unmatched`) doesn't survive that the way the sibling's did.
    # on_new_request()'s very first check is `if request.status !=
    # RequestStatus.OPEN or is_expired(request): return []`, which returns
    # before request_b -- the one with no candidate yet -- ever reaches the
    # "pool it for later" line below. Confirmed this was real, not
    # theoretical, with a live script before this fix: monkeypatching
    # scoring.datetime to read "now" as the day after these hardcoded
    # windows (2026-12-02), both on_new_request() calls still return [] (no
    # change there), but request_b was *not* in engine._unmatched afterward
    # -- the literal opposite of what this test has always asserted. Today
    # is 2026-11-29, so this test was two days from quietly going red with
    # no code change at all, the exact failure mode test 54's own fix
    # describes for a different test. Anchoring both windows to the real
    # clock at run time instead closes it the same way that fix did.
    engine = MatchingEngine()
    point_p = Location(lat=38.8462, lng=-77.3064)
    point_q = Location(lat=38.8500, lng=-77.3100)
    destination = Location(lat=38.9757, lng=-77.6122)
    now = datetime.utcnow() + timedelta(hours=2)
    morning = OneOffSchedule(
        earliest_departure=now, latest_departure=now + timedelta(minutes=30)
    )
    evening = OneOffSchedule(
        earliest_departure=now + timedelta(hours=13),
        latest_departure=now + timedelta(hours=13, minutes=30),
    )
    request_a = RideRequest(
        rider_id="a",
        origin=point_p,
        destination=destination,
        schedule=morning,
        contact="555-0312",
    )
    request_b = RideRequest(
        rider_id="b",
        origin=point_q,
        destination=destination,
        schedule=evening,
        contact="555-0313",
    )

    first_matches = engine.on_new_request(request_a)
    second_matches = engine.on_new_request(request_b)

    assert first_matches == []
    assert second_matches == []
    assert request_a.status == RequestStatus.OPEN
    assert request_b.status == RequestStatus.OPEN
    assert request_b in engine._unmatched


def test_match_batch_skips_an_expired_open_request():
    # rider-1/rider-7 are the known-good pair (test_match_batch_matches_
    # close_same_direction_pair above); backdating rider-1's window into
    # the past should pull it out of matching entirely (TASKS.md #14)
    # rather than letting it win the slot a still-live request could use.
    requests = _sample_copy()
    rider_1 = requests[0]
    rider_7_id = requests[6].id
    now = datetime.utcnow()
    rider_1.schedule = OneOffSchedule(
        earliest_departure=now - timedelta(hours=2),
        latest_departure=now - timedelta(hours=1),
    )

    matches = MatchingEngine().match_batch(requests)

    matched_ids = {rid for m in matches for rid in m.request_ids}
    assert rider_1.id not in matched_ids
    assert rider_7_id not in matched_ids
    assert rider_1.status == RequestStatus.OPEN  # never flipped, just excluded


def test_on_new_request_does_not_match_or_pool_an_expired_incoming_request():
    engine = MatchingEngine()
    by_rider = {r.rider_id: r for r in _sample_copy()}
    rider_1 = by_rider["rider-1"]
    now = datetime.utcnow()
    rider_1.schedule = OneOffSchedule(
        earliest_departure=now - timedelta(hours=2),
        latest_departure=now - timedelta(hours=1),
    )

    matches = engine.on_new_request(rider_1)

    assert matches == []
    assert rider_1 not in engine._unmatched


def test_on_new_request_skips_a_candidate_that_expired_while_pooled():
    engine = MatchingEngine()
    by_rider = {r.rider_id: r for r in _sample_copy()}
    rider_1 = by_rider["rider-1"]
    now = datetime.utcnow()
    rider_1.schedule = OneOffSchedule(
        earliest_departure=now - timedelta(hours=2),
        latest_departure=now - timedelta(hours=1),
    )
    engine._unmatched.append(rider_1)

    matches = engine.on_new_request(by_rider["rider-7"])

    assert matches == []
    assert by_rider["rider-7"] in engine._unmatched
    assert rider_1.status == RequestStatus.OPEN


def test_on_new_request_purges_an_expired_pool_member_instead_of_leaving_it_forever():
    # test_on_new_request_skips_a_candidate_that_expired_while_pooled just
    # above proves an expired pool member never wins a match -- this proves
    # the other half, which that test never checked: it doesn't just lose
    # every future scoring round, it actually leaves the pool, instead of
    # sitting in self._unmatched for the rest of the process's life. Before
    # this fix, nothing anywhere ever pruned self._unmatched -- every
    # one-off request a real user posts and never matches (routine, not
    # rare, for SCOPE.md's actual ~1,000-person deployment) stayed there,
    # unbounded, for as long as the process ran, making both the pool
    # itself and the bucketing index rebuilt from it on every single call
    # grow forever. Confirmed real, not theoretical, with a live script
    # before writing this fix: pooled a request whose window was a second
    # from passing, let real wall-clock time carry it past that window,
    # then ran an unrelated request through on_new_request() -- the expired
    # request was still sitting in self._unmatched afterward.
    engine = MatchingEngine()
    by_rider = {r.rider_id: r for r in _sample_copy()}
    rider_1 = by_rider["rider-1"]
    now = datetime.utcnow()
    rider_1.schedule = OneOffSchedule(
        earliest_departure=now - timedelta(hours=2),
        latest_departure=now - timedelta(hours=1),
    )
    engine._unmatched.append(rider_1)

    # rider-9 (Falls Church -> Centerville) shares no corridor with rider-1
    # (Fairfax -> Aldie) -- any unrelated arrival is enough to trigger the
    # sweep, it doesn't need to be a real candidate for rider-1 at all.
    engine.on_new_request(by_rider["rider-9"])

    assert rider_1 not in engine._unmatched


def _full_car_recurring_request(rider_id: str, seats_needed: int) -> RideRequest:
    # SCOPE.md's "a friend posting on behalf of a couple of others," taken
    # to the vehicle's own limit -- a real, valid trip, not a malformed
    # fixture. Recurring, not one-off, is the point: a RecurringSchedule
    # never expires (scoring.is_expired() always returns False for one), so
    # nothing's window-based ever removes it from the pool the way task 44's
    # expiry prune does for a one-off.
    return RideRequest(
        rider_id=rider_id,
        origin=Location(lat=38.8462, lng=-77.3064),
        destination=Location(lat=38.9586, lng=-77.3570),
        schedule=RecurringSchedule(
            weekdays=[0, 1, 2, 3, 4],
            earliest_departure_time=time(9, 0),
            latest_departure_time=time(9, 30),
        ),
        seats_needed=seats_needed,
        contact="555-0400",
    )


def test_on_new_request_does_not_pool_a_request_no_partner_could_ever_fit():
    # capacity_fits() needs a.seats_needed + b.seats_needed <=
    # vehicle_capacity, and the smallest possible b.seats_needed is 1
    # (Field(ge=1)) -- so a request whose own seats_needed already equals
    # DEFAULT_VEHICLE_CAPACITY can never satisfy that for *any* partner, no
    # matter how compatible one would otherwise be. Confirmed real, not
    # theoretical, with a live script before this fix: on_new_request()
    # pooled exactly this request on arrival (no check at all for "could
    # this ever match anyone"), then ran 50 unrelated, mutually-compatible
    # requests through the same engine one at a time -- every one of those
    # 50 paired off and left the pool normally, but this one was still
    # sitting in self._unmatched afterward, with nothing anywhere having
    # ever touched it, and nothing ever would: a RecurringSchedule never
    # expires, so task 44's own expiry prune doesn't reach it either.
    engine = MatchingEngine()
    full_car = _full_car_recurring_request("rider-full-car", DEFAULT_VEHICLE_CAPACITY)

    matches = engine.on_new_request(full_car)

    assert matches == []
    assert full_car not in engine._unmatched
    assert full_car.status == RequestStatus.OPEN  # still a real, open, visible request


def test_on_new_request_purges_a_capacity_impossible_pool_member_instead_of_leaving_it_forever():
    # The other half of the fix above, same shape as
    # test_on_new_request_purges_an_expired_pool_member_instead_of_leaving_it_forever:
    # a member that's already sitting in the pool (e.g. one pooled before
    # this fix existed) gets swept out by the same prune that now runs at
    # the top of every incremental call, not just kept out of the pool on
    # its own way in.
    engine = MatchingEngine()
    full_car = _full_car_recurring_request(
        "rider-full-car-already-pooled", DEFAULT_VEHICLE_CAPACITY
    )
    engine._unmatched.append(full_car)

    by_rider = {r.rider_id: r for r in _sample_copy()}
    # Any unrelated arrival is enough to trigger the sweep -- it doesn't
    # need to be a real candidate for full_car at all.
    engine.on_new_request(by_rider["rider-9"])

    assert full_car not in engine._unmatched


def test_remove_from_pool_drops_a_pooled_request_by_id():
    engine = MatchingEngine()
    by_rider = {r.rider_id: r for r in _sample_copy()}
    engine._unmatched.append(by_rider["rider-1"])

    engine.remove_from_pool(by_rider["rider-1"].id)

    assert engine._unmatched == []


def test_remove_from_pool_is_a_noop_for_an_id_never_pooled():
    engine = MatchingEngine()
    by_rider = {r.rider_id: r for r in _sample_copy()}
    engine._unmatched.append(by_rider["rider-1"])

    engine.remove_from_pool(by_rider["rider-7"].id)  # never pooled

    assert engine._unmatched == [by_rider["rider-1"]]


def test_on_new_request_does_not_resurrect_a_request_cancelled_mid_prune(monkeypatch):
    # A different race than test_a_cancelled_pooled_request_cannot_win_a_
    # later_match_slot below: that one's remove_from_pool() call happens
    # cleanly, with nothing else touching self._unmatched at the same
    # moment. This covers remove_from_pool() landing *during* the
    # prune-and-rebuild step at the very top of on_new_request() -- a real
    # possibility, not a contrived one: that prune step runs on this
    # engine's one asyncio event-loop thread (run_forever()'s own task) on
    # *every* call, but POST /requests/{id}/cancel's cancel_request()
    # (app/router.py) calls remove_from_pool() directly from a sync
    # FastAPI route, which Starlette dispatches to a real threadpool
    # worker -- a genuinely different OS thread, with nothing
    # serializing it against whatever this engine is doing to
    # self._unmatched at that exact moment, before self._unmatched_lock.
    #
    # Without that lock, the prune step's `self._unmatched = [r for r in
    # self._unmatched if ...]` reads a snapshot, takes real time building
    # the filtered list (not one atomic step), and writes the result back
    # -- so a remove_from_pool() that reads the *same* snapshot, removes
    # its target, and writes its own result back *first* gets silently
    # undone the moment the prune step's own (stale) result lands on top
    # of it, putting a request its own poster already got a 200 for
    # cancelling right back into live contention for a future match.
    #
    # Forces that exact interleaving deterministically (same technique as
    # test_on_new_request_does_not_revert_a_cancel_of_its_own_best_candidate
    # below): pauses the prune step's own can_ever_be_matched() check
    # mid-iteration -- while it's still looking at a *different*,
    # unrelated pool member, after it's already decided to keep the real
    # cancel target -- runs a real remove_from_pool() for that cancel
    # target from another thread in that exact window, then lets the
    # paused prune step resume into its own self._unmatched reassignment.
    # Ran this against the pre-fix code (temporarily reverting just the
    # self._unmatched_lock additions in app/matching/engine.py) to confirm
    # it actually fails there -- cancel_target was back in self._unmatched
    # afterward, not just that it passes now.
    engine = MatchingEngine()
    cancel_target = _store_backed_request("rider-prune-race-target", 38.0, -76.0)
    unrelated_member = _store_backed_request("rider-prune-race-unrelated", 38.1, -76.1)
    # Order matters: the prune step's list comprehension processes
    # self._unmatched in order, so cancel_target is already kept in its
    # own (stale) accumulator by the time the predicate pauses on
    # unrelated_member -- the same shape a real cancel landing partway
    # through a real pool's iteration would have.
    engine._unmatched.extend([cancel_target, unrelated_member])

    reached = threading.Event()
    release = threading.Event()
    real_can_ever_be_matched = engine_module.can_ever_be_matched

    def pausing_can_ever_be_matched(request, vehicle_capacity):
        if request.id == unrelated_member.id:
            reached.set()
            release.wait(timeout=5)
        return real_can_ever_be_matched(request, vehicle_capacity)

    monkeypatch.setattr(
        engine_module, "can_ever_be_matched", pausing_can_ever_be_matched
    )

    # Far from both pool members (no shared H3 bucket), so this doesn't
    # need to be a real candidate for either of them -- only the prune
    # step at the top of on_new_request() matters here.
    incoming = _store_backed_request("rider-prune-race-incoming", 39.5, -78.5)
    result: dict = {}

    def run_on_new_request():
        result["matches"] = engine.on_new_request(incoming)

    worker = threading.Thread(target=run_on_new_request)
    worker.start()
    assert reached.wait(timeout=5), "prune step never reached the paused member"

    # Mirrors router.py's cancel_request() exactly, run concurrently from
    # what's really a separate thread in production.
    canceller = threading.Thread(
        target=engine.remove_from_pool, args=(cancel_target.id,)
    )
    canceller.start()
    release.set()
    worker.join(timeout=5)
    canceller.join(timeout=5)

    assert result["matches"] == []
    assert cancel_target not in engine._unmatched
    assert unrelated_member in engine._unmatched
    assert incoming in engine._unmatched


def test_a_cancelled_pooled_request_cannot_win_a_later_match_slot():
    # TASKS.md #15's own acceptance wording: prove a cancelled request
    # can't win a match slot. remove_from_pool() is what POST
    # /requests/{id}/cancel calls -- rider-1 sitting in the pool,
    # "cancelled" (removed), then rider-7 arrives and would have matched
    # rider-1 (the known-good pair) but now has nothing to match.
    engine = MatchingEngine()
    by_rider = {r.rider_id: r for r in _sample_copy()}
    engine._unmatched.append(by_rider["rider-1"])

    engine.remove_from_pool(by_rider["rider-1"].id)
    matches = engine.on_new_request(by_rider["rider-7"])

    assert matches == []
    assert by_rider["rider-7"] in engine._unmatched
    assert (
        by_rider["rider-1"].status == RequestStatus.OPEN
    )  # never touched by remove_from_pool


def test_on_new_request_matches_close_pair_scoring_only_bucketed_candidates(
    monkeypatch,
):
    # Seed a pool of several requests, most nowhere near rider-7's corridor
    # -- bucketing should keep on_new_request from scoring against most of
    # them, which this asserts on the compatibility_score call count, not
    # just the match outcome (TASKS.md #5's own acceptance wording).
    engine = MatchingEngine()
    by_rider = {r.rider_id: r for r in _sample_copy()}
    for rider_id in ("rider-1", "rider-3", "rider-4", "rider-6", "rider-9"):
        engine._unmatched.append(by_rider[rider_id])

    call_count = 0
    original_score = engine_module.compatibility_score

    def counting_score(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        return original_score(*args, **kwargs)

    monkeypatch.setattr(engine_module, "compatibility_score", counting_score)

    matches = engine.on_new_request(by_rider["rider-7"])

    assert len(matches) == 1
    assert set(matches[0].request_ids) == {
        by_rider["rider-7"].id,
        by_rider["rider-1"].id,
    }
    # Only rider-1 shares rider-7's H3 neighborhood on both ends: scoring
    # ran once, not once per request in the 5-request pool.
    assert call_count == 1
    assert by_rider["rider-1"] not in engine._unmatched
    assert len(engine._unmatched) == 4


def test_on_new_request_joins_pool_when_no_candidate_matches():
    engine = MatchingEngine()
    by_rider = {r.rider_id: r for r in _sample_copy()}

    matches = engine.on_new_request(by_rider["rider-6"])  # Manassas -> Sterling, alone

    assert matches == []
    assert by_rider["rider-6"] in engine._unmatched
    assert by_rider["rider-6"].status == RequestStatus.OPEN


def test_on_new_request_matches_across_two_sequential_arrivals():
    # Requests trickling in one at a time (docs/MATCHING_ALGORITHM.md's
    # real-time model): the first has nothing to match yet, the second
    # closes the loop.
    engine = MatchingEngine()
    by_rider = {r.rider_id: r for r in _sample_copy()}

    first_matches = engine.on_new_request(by_rider["rider-1"])
    assert first_matches == []
    assert by_rider["rider-1"].status == RequestStatus.OPEN

    second_matches = engine.on_new_request(by_rider["rider-7"])
    assert len(second_matches) == 1
    assert set(second_matches[0].request_ids) == {
        by_rider["rider-1"].id,
        by_rider["rider-7"].id,
    }
    assert by_rider["rider-1"].status == RequestStatus.MATCHED
    assert by_rider["rider-7"].status == RequestStatus.MATCHED
    assert engine._unmatched == []


def test_on_new_request_matches_a_recurring_rider_against_next_weeks_one_off_occurrence(
    monkeypatch,
):
    # app/matching/scoring.py's expand_schedule() used to anchor every
    # weekday to the Monday-Sunday week *containing* "today," not that
    # weekday's next real occurrence -- silently landing on a date in the
    # past for any weekday earlier in the week than today. Confirmed real,
    # not theoretical, with a live script before that fix: from a real
    # Thursday, a recurring rider posting "every Monday, 9:00-9:30" and a
    # one-off rider posting the very next Monday, 9:05-9:20 -- same
    # origin/destination, a textbook match on every other dimension --
    # never matched, because the recurring side expanded to the Monday 3
    # days *before* reference_date while the one-off side had the real
    # upcoming Monday, so temporal_score() saw two different calendar dates
    # and scored 0.0 overlap. Pin "today" to that same Thursday here so
    # this doesn't depend on which real day the suite happens to run on.
    monkeypatch.setattr(scoring_module, "date", _FixedDate)
    monkeypatch.setattr(scoring_module, "datetime", _FixedDateTime)

    origin = Location(lat=38.8462, lng=-77.3064)
    destination = Location(lat=38.9757, lng=-77.6122)
    recurring_rider = RideRequest(
        rider_id="recurring-commuter",
        origin=origin,
        destination=destination,
        schedule=RecurringSchedule(
            weekdays=[0],
            earliest_departure_time=time(9, 0),
            latest_departure_time=time(9, 30),
        ),
        contact="555-0301",
    )
    upcoming_monday = _FixedDate.today() + timedelta(
        days=(0 - _FixedDate.today().weekday()) % 7
    )
    one_off_rider = RideRequest(
        rider_id="one-off-rider",
        origin=origin,
        destination=destination,
        schedule=OneOffSchedule(
            earliest_departure=datetime.combine(upcoming_monday, time(9, 5)),
            latest_departure=datetime.combine(upcoming_monday, time(9, 20)),
        ),
        contact="555-0302",
    )

    engine = MatchingEngine()
    assert engine.on_new_request(recurring_rider) == []
    matches = engine.on_new_request(one_off_rider)

    assert len(matches) == 1
    assert set(matches[0].request_ids) == {recurring_rider.id, one_off_rider.id}
    assert recurring_rider.status == RequestStatus.MATCHED
    assert one_off_rider.status == RequestStatus.MATCHED


def test_on_new_request_matches_a_recurring_rider_against_a_one_off_occurrence_weeks_out():
    # The test just above fixed expand_schedule() anchoring a recurring
    # weekday to the *past* instead of its next real occurrence -- but
    # on_new_request()/match_batch() still called expand_schedule() with
    # no reference_date at all, which defaults to today. That only ever
    # reaches the *nearest* upcoming occurrence of each weekday (0-6 days
    # out), which happens to be enough for a one-off rider whose own date
    # falls within that window, but nothing bounds how far in the future a
    # OneOffSchedule's own earliest_departure/latest_departure can be.
    # Confirmed this was real, not theoretical, with a live script before
    # this fix: a recurring commuter ("every Monday, 9:00-9:30") pooled via
    # on_new_request(), then a one-off rider posting for a Monday *three
    # weeks out* at the same origin/destination with an overlapping time
    # window -- a textbook match on every other dimension -- never
    # matched, because expand_schedule(candidate.schedule) (the recurring
    # side) always anchored to today's real date and only ever produced
    # *this* week's Monday, not the one three weeks out the one-off rider
    # actually asked for.
    origin = Location(lat=38.8462, lng=-77.3064)
    destination = Location(lat=38.9757, lng=-77.6122)
    recurring_rider = RideRequest(
        rider_id="recurring-commuter-far-future",
        origin=origin,
        destination=destination,
        schedule=RecurringSchedule(
            weekdays=[0],
            earliest_departure_time=time(9, 0),
            latest_departure_time=time(9, 30),
        ),
        contact="555-0303",
    )
    today = date.today()
    far_monday = today + timedelta(days=(0 - today.weekday()) % 7 + 14)
    one_off_rider = RideRequest(
        rider_id="one-off-rider-far-future",
        origin=origin,
        destination=destination,
        schedule=OneOffSchedule(
            earliest_departure=datetime.combine(far_monday, time(9, 5)),
            latest_departure=datetime.combine(far_monday, time(9, 20)),
        ),
        contact="555-0304",
    )

    engine = MatchingEngine()
    assert engine.on_new_request(recurring_rider) == []
    matches = engine.on_new_request(one_off_rider)

    assert len(matches) == 1
    assert set(matches[0].request_ids) == {recurring_rider.id, one_off_rider.id}
    assert recurring_rider.status == RequestStatus.MATCHED
    assert one_off_rider.status == RequestStatus.MATCHED


def test_on_new_request_does_not_crash_scoring_a_one_off_rider_dated_near_date_max():
    # Same root cause as the test just above (expand_schedule() anchoring a
    # RecurringSchedule to a one-off rider's own real calendar date), but
    # the overflow side of it: nothing in OneOffSchedule's own validator
    # (app/schemas.py) bounds how far in the *future*
    # earliest_departure/latest_departure can be, so a one-off rider dated
    # within days of date.max (9999-12-31) can push
    # expand_schedule()'s `reference_date + timedelta(days=days_ahead)`
    # straight past the range `date` can represent. Confirmed real with a
    # live engine/store call before this fix: pooling a RecurringSchedule
    # rider, then submitting a OneOffSchedule rider dated 9999-12-29 (valid
    # per OneOffSchedule's own checks -- it only validates ordering, not
    # range) raised a bare `OverflowError: date value out of range` out of
    # on_new_request() itself, dropping that request mid-scoring before it
    # ever reached self._unmatched: a normal 201 at the API layer, but a
    # row that can never match anyone, with nothing surfacing that
    # anything went wrong.
    origin = Location(lat=38.8462, lng=-77.3064)
    destination = Location(lat=38.9757, lng=-77.6122)
    recurring_rider = RideRequest(
        rider_id="recurring-commuter-near-date-max",
        origin=origin,
        destination=destination,
        schedule=RecurringSchedule(
            weekdays=[0, 1, 2, 3, 4, 5, 6],
            earliest_departure_time=time(9, 0),
            latest_departure_time=time(9, 30),
        ),
        contact="555-0305",
    )
    near_max_rider = RideRequest(
        rider_id="one-off-rider-near-date-max",
        origin=origin,
        destination=destination,
        schedule=OneOffSchedule(
            earliest_departure=datetime(9999, 12, 29, 9, 0),
            latest_departure=datetime(9999, 12, 29, 9, 30),
        ),
        contact="555-0306",
    )

    engine = MatchingEngine()
    assert engine.on_new_request(recurring_rider) == []

    matches = engine.on_new_request(near_max_rider)  # must not raise OverflowError

    assert len(matches) == 1
    assert set(matches[0].request_ids) == {recurring_rider.id, near_max_rider.id}


def test_match_batch_matches_a_recurring_rider_against_a_one_off_occurrence_weeks_out():
    # Same gap as the on_new_request() version just above, in
    # match_batch()'s own (separate) call sites for the same
    # expand_schedule() helper -- kept consistent with it even though
    # nothing in this codebase actually calls match_batch() outside tests
    # (run_forever()/on_new_request() is the only path a real request ever
    # goes through), the same reasoning task 53's own note already gives
    # for why match_batch() and on_new_request() need to agree with each
    # other on this.
    origin = Location(lat=38.8462, lng=-77.3064)
    destination = Location(lat=38.9757, lng=-77.6122)
    recurring_rider = RideRequest(
        rider_id="recurring-commuter-batch-far-future",
        origin=origin,
        destination=destination,
        schedule=RecurringSchedule(
            weekdays=[0],
            earliest_departure_time=time(9, 0),
            latest_departure_time=time(9, 30),
        ),
        contact="555-0305",
    )
    today = date.today()
    far_monday = today + timedelta(days=(0 - today.weekday()) % 7 + 14)
    one_off_rider = RideRequest(
        rider_id="one-off-rider-batch-far-future",
        origin=origin,
        destination=destination,
        schedule=OneOffSchedule(
            earliest_departure=datetime.combine(far_monday, time(9, 5)),
            latest_departure=datetime.combine(far_monday, time(9, 20)),
        ),
        contact="555-0306",
    )

    matches = MatchingEngine().match_batch([recurring_rider, one_off_rider])

    assert len(matches) == 1
    assert set(matches[0].request_ids) == {recurring_rider.id, one_off_rider.id}


@pytest.mark.asyncio
async def test_run_forever_publishes_match_for_two_submitted_requests():
    # The asyncio.Queue-backed pipeline: submit() feeds `incoming`,
    # run_forever() drains it via on_new_request() and publishes matches to
    # every subscribe()'d queue -- the consumer side TASKS.md #6 wires a
    # WebSocket to.
    engine = MatchingEngine()
    by_rider = {r.rider_id: r for r in _sample_copy()}
    subscriber = engine.subscribe()

    worker = asyncio.create_task(engine.run_forever())
    await engine.submit(by_rider["rider-1"])
    await engine.submit(by_rider["rider-7"])
    await engine.incoming.join()

    worker.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await worker

    assert subscriber.qsize() == 1
    match = subscriber.get_nowait()
    assert set(match.request_ids) == {by_rider["rider-1"].id, by_rider["rider-7"].id}


@pytest.mark.asyncio
async def test_run_forever_does_not_retain_a_match_anywhere_when_nothing_is_subscribed():
    # run_forever() used to put() every match onto a `self.matches` queue
    # regardless of whether anything was subscribed to it -- in the actual
    # app, nothing is: app/router.py's stream_matches() only ever reads
    # from a subscribe()'d queue, and app/simulate.py reads one real
    # WebSocket connection per posted request, not this engine attribute
    # directly. With no consumer anywhere, every match ever made sat in
    # that queue, growing by one per match, for the life of the process --
    # a real, unbounded memory leak over SCOPE.md's actual ~1,000-person
    # deployment (run continuously, not restarted after each match), not a
    # one-off cost. Confirmed with a live script before this fix: 200
    # ordinary compatible pairs run through a real engine with no
    # WebSocket ever connected left `engine.matches.qsize() == 200`.
    # There's nothing left on the engine to even ask this question of a
    # bare `match_batch()`/`on_new_request()` call already proves it
    # doesn't retain anything on its own; this proves the same for the
    # real run_forever()/subscribe() pipeline, with zero subscribers.
    engine = MatchingEngine()
    by_rider = {r.rider_id: r for r in _sample_copy()}
    assert not hasattr(engine, "matches")

    worker = asyncio.create_task(engine.run_forever())
    await engine.submit(by_rider["rider-1"])
    await engine.submit(by_rider["rider-7"])
    await engine.incoming.join()

    worker.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await worker

    assert engine._subscribers == []


@pytest.mark.asyncio
async def test_run_forever_broadcasts_match_to_every_subscriber():
    # TASKS.md #12 needs two simultaneous WebSocket connections (two
    # browser tabs) to both see the same match -- subscribe() is what
    # makes that a real broadcast instead of the two connections splitting
    # a single shared queue competing-consumer style.
    engine = MatchingEngine()
    by_rider = {r.rider_id: r for r in _sample_copy()}

    subscriber_a = engine.subscribe()
    subscriber_b = engine.subscribe()

    worker = asyncio.create_task(engine.run_forever())
    await engine.submit(by_rider["rider-1"])
    await engine.submit(by_rider["rider-7"])
    await engine.incoming.join()

    worker.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await worker

    match_a = subscriber_a.get_nowait()
    match_b = subscriber_b.get_nowait()
    assert set(match_a.request_ids) == {by_rider["rider-1"].id, by_rider["rider-7"].id}
    assert set(match_b.request_ids) == {by_rider["rider-1"].id, by_rider["rider-7"].id}


@pytest.mark.asyncio
async def test_run_forever_survives_on_new_request_raising(monkeypatch):
    # Confirmed this was real, not theoretical, before the fix: without a
    # try/except around on_new_request() inside the loop, an exception
    # (e.g. a transient DB error from store.save()) propagated out of
    # run_forever() and ended the background task for good -- every
    # request submitted after the failing one just sat in `incoming`
    # forever, never matched, with nothing telling a caller the pipeline
    # had died. This proves the opposite: one request's on_new_request()
    # raising doesn't stop the next, unrelated request from matching
    # normally on the same still-running worker.
    engine = MatchingEngine()
    by_rider = {r.rider_id: r for r in _sample_copy()}
    subscriber = engine.subscribe()

    original_on_new_request = engine.on_new_request
    calls = {"n": 0}

    def flaky_on_new_request(request):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated transient failure")
        return original_on_new_request(request)

    monkeypatch.setattr(engine, "on_new_request", flaky_on_new_request)

    worker = asyncio.create_task(engine.run_forever())
    await engine.submit(by_rider["rider-6"])  # calls[1] -- raises, dropped
    await engine.submit(by_rider["rider-1"])  # calls[2] -- real matching resumes
    await engine.submit(by_rider["rider-7"])  # calls[3] -- matches rider-1
    await engine.incoming.join()

    assert not worker.done(), "run_forever() must not die from one bad request"
    worker.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await worker

    assert subscriber.qsize() == 1
    match = subscriber.get_nowait()
    assert set(match.request_ids) == {by_rider["rider-1"].id, by_rider["rider-7"].id}


def test_on_new_request_does_not_revert_a_cancel_of_its_own_best_candidate(monkeypatch):
    # A different race than test_run_forever_does_not_match_a_request_
    # cancelled_while_still_queued above: that one covers a request still
    # sitting in `incoming`. This one covers a request already sitting in
    # self._unmatched (pooled, scoreable) that gets cancelled *while*
    # on_new_request() is in the middle of scoring it as the best
    # candidate for a brand-new incoming request -- POST
    # /requests/{id}/cancel's cancel_request() (app/router.py) is a sync
    # FastAPI route, which Starlette dispatches to a threadpool worker, not
    # the event loop this engine's on_new_request() runs on, so the two
    # really can overlap. Forces that exact interleaving deterministically
    # by pausing on_new_request() mid-scoring (via a monkeypatched
    # compatibility_score, called while best_candidate is still being
    # decided), running the real cancel sequence against the pool's only
    # candidate from another thread, then letting on_new_request() resume
    # into its post-scoring recheck.
    session_factory = make_session_factory()
    store = RequestStore(session_factory)
    engine = MatchingEngine(store=store)

    candidate = _store_backed_request("rider-pool-race-candidate", 38.8462, -77.3064)
    incoming = _store_backed_request("rider-pool-race-incoming", 38.8500, -77.3100)
    store.add(candidate)
    store.add(incoming)
    engine._unmatched.append(candidate)

    reached = threading.Event()
    release = threading.Event()
    real_score = engine_module.compatibility_score

    def pausing_score(*args, **kwargs):
        if not reached.is_set():
            reached.set()
            release.wait(timeout=5)
        return real_score(*args, **kwargs)

    monkeypatch.setattr(engine_module, "compatibility_score", pausing_score)

    result: dict = {}

    def run_on_new_request():
        try:
            result["matches"] = engine.on_new_request(incoming)
        except Exception as exc:  # pragma: no cover -- only hit pre-fix
            result["exception"] = exc

    worker = threading.Thread(target=run_on_new_request)
    worker.start()
    assert reached.wait(timeout=5), "on_new_request never reached scoring"

    # Mirrors router.py's cancel_request() exactly, run concurrently from
    # what's really a separate thread in production: a fresh copy flips to
    # CANCELLED and saves, then drops out of the pool.
    fresh_candidate = store.get(candidate.id)
    fresh_candidate.status = RequestStatus.CANCELLED
    fresh_candidate.status_changed_at = datetime.utcnow()
    store.save(fresh_candidate)
    engine.remove_from_pool(candidate.id)

    release.set()
    worker.join(timeout=5)

    assert "exception" not in result, (
        f"on_new_request raised: {result.get('exception')!r}"
    )
    assert result["matches"] == []
    assert store.get(candidate.id).status == RequestStatus.CANCELLED
    assert store.get(candidate.id).matched_with is None
    assert store.get(incoming.id).status == RequestStatus.OPEN
    assert incoming in engine._unmatched
    assert candidate not in engine._unmatched


def test_on_new_request_does_not_revert_a_cancel_of_the_incoming_request_itself(
    monkeypatch,
):
    # The third leg of the same triangle: test_run_forever_does_not_match_
    # a_request_cancelled_while_still_queued covers a request still sitting
    # in `incoming`, and test_on_new_request_does_not_revert_a_cancel_of_
    # its_own_best_candidate (just above) covers an already-pooled
    # candidate getting cancelled mid-scoring. This covers the remaining
    # gap: the *incoming* request itself -- not yet pooled, so
    # remove_from_pool() can't reach it either -- getting cancelled by its
    # own poster during that same scoring window, before on_new_request()
    # commits a match. Same interleaving trick as the test above, just
    # cancelling `incoming` instead of `candidate` once scoring is paused.
    session_factory = make_session_factory()
    store = RequestStore(session_factory)
    engine = MatchingEngine(store=store)

    candidate = _store_backed_request(
        "rider-incoming-race-candidate", 38.8462, -77.3064
    )
    incoming = _store_backed_request("rider-incoming-race-incoming", 38.8500, -77.3100)
    store.add(candidate)
    store.add(incoming)
    engine._unmatched.append(candidate)

    reached = threading.Event()
    release = threading.Event()
    real_score = engine_module.compatibility_score

    def pausing_score(*args, **kwargs):
        if not reached.is_set():
            reached.set()
            release.wait(timeout=5)
        return real_score(*args, **kwargs)

    monkeypatch.setattr(engine_module, "compatibility_score", pausing_score)

    result: dict = {}

    def run_on_new_request():
        try:
            result["matches"] = engine.on_new_request(incoming)
        except Exception as exc:  # pragma: no cover -- only hit pre-fix
            result["exception"] = exc

    worker = threading.Thread(target=run_on_new_request)
    worker.start()
    assert reached.wait(timeout=5), "on_new_request never reached scoring"

    # Mirrors router.py's cancel_request() exactly, but against the
    # incoming request itself -- it isn't pooled yet, so
    # remove_from_pool() is a no-op here, same as the real race.
    fresh_incoming = store.get(incoming.id)
    fresh_incoming.status = RequestStatus.CANCELLED
    fresh_incoming.status_changed_at = datetime.utcnow()
    store.save(fresh_incoming)
    engine.remove_from_pool(incoming.id)

    release.set()
    worker.join(timeout=5)

    assert "exception" not in result, (
        f"on_new_request raised: {result.get('exception')!r}"
    )
    assert result["matches"] == []
    assert store.get(incoming.id).status == RequestStatus.CANCELLED
    assert store.get(incoming.id).matched_with is None
    assert store.get(candidate.id).status == RequestStatus.OPEN
    assert store.get(candidate.id).matched_with is None
    assert candidate in engine._unmatched
    assert incoming not in engine._unmatched


def test_on_new_request_does_not_revert_a_cancel_that_lands_right_before_its_own_write(
    monkeypatch,
):
    # The sliver the two race tests just above don't reach: both of them
    # cancel *during scoring*, which the post-scoring rechecks (the ones
    # those two tests exist to prove) catch cleanly. This one cancels
    # *after* the second recheck has already passed -- both sides still
    # OPEN -- but before the matched_at write that follows it actually
    # lands. "Recheck right before writing" is still a separate read
    # followed by a separate write, so there's always some nonzero gap
    # between them, exactly the same shape save_if_open() closed for
    # cancel_request() (task 51) -- just on the engine's own match-commit
    # side this time, which used two separate save() calls with the same
    # gap neither recheck above can close. Pauses right after
    # on_new_request()'s own matched_at := datetime.utcnow() call (its
    # first action once both rechecks have passed) via a monkeypatched
    # datetime, runs the real cancel_request() sequence against the pooled
    # candidate from another thread in that exact gap, then lets
    # on_new_request() resume into its write.
    session_factory = make_session_factory()
    store = RequestStore(session_factory)
    engine = MatchingEngine(store=store)

    candidate = _store_backed_request("rider-write-race-candidate", 38.8462, -77.3064)
    incoming = _store_backed_request("rider-write-race-incoming", 38.8500, -77.3100)
    store.add(candidate)
    store.add(incoming)
    engine._unmatched.append(candidate)

    reached = threading.Event()
    release = threading.Event()
    real_datetime = engine_module.datetime

    class PausingDatetime(real_datetime):
        _fired = False

        @classmethod
        def utcnow(cls):
            if not cls._fired:
                cls._fired = True
                reached.set()
                release.wait(timeout=5)
            return real_datetime.utcnow()

    monkeypatch.setattr(engine_module, "datetime", PausingDatetime)

    result: dict = {}

    def run_on_new_request():
        try:
            result["matches"] = engine.on_new_request(incoming)
        except Exception as exc:  # pragma: no cover -- only hit pre-fix
            result["exception"] = exc

    worker = threading.Thread(target=run_on_new_request)
    worker.start()
    assert reached.wait(timeout=5), "on_new_request never reached its own write"

    # Mirrors router.py's cancel_request() exactly, run concurrently from
    # what's really a separate thread in production, landing in the gap
    # between on_new_request()'s matched_at timestamp and its actual write.
    fresh_candidate = store.get(candidate.id)
    fresh_candidate.status = RequestStatus.CANCELLED
    fresh_candidate.status_changed_at = datetime.utcnow()
    assert store.save_if_open(fresh_candidate) is True
    engine.remove_from_pool(candidate.id)

    release.set()
    worker.join(timeout=5)

    assert "exception" not in result, (
        f"on_new_request raised: {result.get('exception')!r}"
    )
    assert result["matches"] == []
    assert store.get(candidate.id).status == RequestStatus.CANCELLED
    assert store.get(candidate.id).matched_with is None
    assert store.get(incoming.id).status == RequestStatus.OPEN
    assert store.get(incoming.id).matched_with is None
    assert candidate not in engine._unmatched
    # Not `assert incoming in engine._unmatched`: pydantic models compare
    # by field value, and the fix just below this test's own sibling
    # (test_on_new_request_re_pools_a_fresh_copy_not_the_stale_mutated_object)
    # deliberately re-pools a *fresh* object re-read from the store, not
    # this exact mutated-in-place `incoming` variable (which this
    # function's own losing match attempt already set `.status =
    # MATCHED`/`.matched_with = candidate.id` on, a few lines before the
    # race above even ran) -- so `incoming` itself no longer equals
    # what's actually sitting in the pool, by design. Checking by id is
    # what this test actually means to assert: "the real still-open
    # request ends up back in the pool."
    assert any(r.id == incoming.id for r in engine._unmatched)


def test_on_new_request_re_pools_a_fresh_copy_not_the_stale_mutated_object(monkeypatch):
    # The test just above already covers the race itself (a concurrent
    # cancel of best_candidate landing right before the pair write, so
    # `incoming` loses the race and rejoins the pool) -- but it only
    # asserts the *stored* row and `incoming in engine._unmatched`
    # (equality, which the exact same object trivially satisfies). It
    # never checked what's actually sitting in the pool afterward: by the
    # time on_new_request() re-pools `incoming`, this same function has
    # already mutated it in place a few lines up (`request.status =
    # RequestStatus.MATCHED`, `request.matched_with = best_candidate.id`,
    # for the match attempt that then lost the race) -- re-adding that
    # exact, already-mutated object left a request the store correctly
    # has as OPEN sitting in self._unmatched with status=MATCHED and
    # matched_with pointing at the now-cancelled candidate, even though
    # nothing about the real cancel should have touched `incoming` at
    # all. Confirmed this was real, not theoretical, with a live script
    # before this fix: the exact race below, then reading `.status`/
    # `.matched_with` straight off the object sitting in
    # `engine._unmatched` -- MATCHED and a real (but now-cancelled)
    # candidate id, not OPEN and None, even though `store.get(incoming.id)`
    # correctly read back OPEN/None the whole time.
    session_factory = make_session_factory()
    store = RequestStore(session_factory)
    engine = MatchingEngine(store=store)

    candidate = _store_backed_request("rider-repool-race-candidate", 38.8462, -77.3064)
    incoming = _store_backed_request("rider-repool-race-incoming", 38.8500, -77.3100)
    store.add(candidate)
    store.add(incoming)
    engine._unmatched.append(candidate)

    reached = threading.Event()
    release = threading.Event()
    real_datetime = engine_module.datetime

    class PausingDatetime(real_datetime):
        _fired = False

        @classmethod
        def utcnow(cls):
            if not cls._fired:
                cls._fired = True
                reached.set()
                release.wait(timeout=5)
            return real_datetime.utcnow()

    monkeypatch.setattr(engine_module, "datetime", PausingDatetime)

    result: dict = {}

    def run_on_new_request():
        try:
            result["matches"] = engine.on_new_request(incoming)
        except Exception as exc:  # pragma: no cover -- only hit pre-fix
            result["exception"] = exc

    worker = threading.Thread(target=run_on_new_request)
    worker.start()
    assert reached.wait(timeout=5), "on_new_request never reached its own write"

    # Same race as the test just above: candidate gets cancelled for real,
    # concurrently, right before on_new_request()'s pair write lands.
    fresh_candidate = store.get(candidate.id)
    fresh_candidate.status = RequestStatus.CANCELLED
    fresh_candidate.status_changed_at = datetime.utcnow()
    assert store.save_if_open(fresh_candidate) is True
    engine.remove_from_pool(candidate.id)

    release.set()
    worker.join(timeout=5)

    assert "exception" not in result, (
        f"on_new_request raised: {result.get('exception')!r}"
    )
    assert result["matches"] == []
    assert store.get(incoming.id).status == RequestStatus.OPEN
    assert store.get(incoming.id).matched_with is None

    pooled = [r for r in engine._unmatched if r.id == incoming.id]
    assert len(pooled) == 1
    # The actual regression: the pooled object's own in-memory fields,
    # not just the stored row, must read as the real, still-open request
    # it is -- not as the matched-and-then-reverted object on_new_request()
    # briefly mutated it into during the losing match attempt.
    assert pooled[0].status == RequestStatus.OPEN
    assert pooled[0].matched_with is None


def test_on_new_request_does_not_pool_an_incoming_request_cancelled_during_its_own_candidate_recheck(
    monkeypatch,
):
    # test_on_new_request_does_not_revert_a_cancel_of_its_own_best_candidate
    # (above) already covers best_candidate getting cancelled mid-scoring,
    # and confirms `incoming` correctly rejoins the pool once that
    # recheck's own `self._unmatched.append(request)` fires. But that test
    # only cancels the *candidate* -- it never cancels `request` (the
    # incoming side) in that same window, so it never exercises what that
    # exact append does when `request` is *also* genuinely cancelled, by
    # its own poster, concurrently. The separate recheck a few lines below
    # that's supposed to catch that (`current_request = self._store.get
    # (request.id)`) is never reached here, because the candidate-
    # cancelled branch above it already returned first -- so without its
    # own copy of that same check, a `request` the store correctly has as
    # CANCELLED got re-pooled anyway, with its in-memory `.status` left at
    # whatever it was before this call ever touched it (still OPEN -- this
    # branch returns before the match-commit mutation further down ever
    # runs), silently contradicting the store. Same "stale object outlives
    # the store write that superseded it" shape as this file's other
    # re-pooling fixes (the test above, and
    # test_on_new_request_re_pools_a_fresh_copy_not_the_stale_mutated_object),
    # just reached through the one re-pooling site those didn't touch.
    session_factory = make_session_factory()
    store = RequestStore(session_factory)
    engine = MatchingEngine(store=store)

    candidate = _store_backed_request(
        "rider-double-cancel-candidate", 38.8462, -77.3064
    )
    incoming = _store_backed_request("rider-double-cancel-incoming", 38.8500, -77.3100)
    store.add(candidate)
    store.add(incoming)
    engine._unmatched.append(candidate)

    reached = threading.Event()
    release = threading.Event()
    real_score = engine_module.compatibility_score

    def pausing_score(*args, **kwargs):
        if not reached.is_set():
            reached.set()
            release.wait(timeout=5)
        return real_score(*args, **kwargs)

    monkeypatch.setattr(engine_module, "compatibility_score", pausing_score)

    result: dict = {}

    def run_on_new_request():
        try:
            result["matches"] = engine.on_new_request(incoming)
        except Exception as exc:  # pragma: no cover -- only hit pre-fix
            result["exception"] = exc

    worker = threading.Thread(target=run_on_new_request)
    worker.start()
    assert reached.wait(timeout=5), "on_new_request never reached scoring"

    # Mirrors router.py's cancel_request() exactly, for *both* sides this
    # time, run concurrently from what's really two separate threads in
    # production -- the candidate's own poster and the incoming request's
    # own poster, each cancelling independently while this unrelated
    # on_new_request() call happens to be scoring the two against each
    # other.
    fresh_candidate = store.get(candidate.id)
    fresh_candidate.status = RequestStatus.CANCELLED
    fresh_candidate.status_changed_at = datetime.utcnow()
    store.save(fresh_candidate)
    engine.remove_from_pool(candidate.id)

    fresh_incoming = store.get(incoming.id)
    fresh_incoming.status = RequestStatus.CANCELLED
    fresh_incoming.status_changed_at = datetime.utcnow()
    store.save(fresh_incoming)
    engine.remove_from_pool(incoming.id)

    release.set()
    worker.join(timeout=5)

    assert "exception" not in result, (
        f"on_new_request raised: {result.get('exception')!r}"
    )
    assert result["matches"] == []
    assert store.get(candidate.id).status == RequestStatus.CANCELLED
    assert store.get(incoming.id).status == RequestStatus.CANCELLED
    assert candidate not in engine._unmatched
    # The actual regression: a request the store correctly has as
    # CANCELLED must not be sitting in the live pool at all -- not "if
    # it's pooled, its status should read CANCELLED" (it never would:
    # this object is never mutated before this branch returns, so it'd
    # still read OPEN in-memory either way).
    assert not any(r.id == incoming.id for r in engine._unmatched)


def test_on_new_request_does_not_pool_an_incoming_request_cancelled_while_no_candidate_was_found(
    monkeypatch,
):
    # Every other re-pooling site in on_new_request() (both tests above,
    # plus the comments right above the two rechecks further down this
    # function) rechecks the store before trusting an in-memory `request`
    # object, because POST /requests/{id}/cancel runs on its own
    # threadpool worker and can land mid-scoring. The "no compatible
    # candidate found" branch (`if best_candidate is None:`) was the one
    # site in this whole function that never did -- it pooled `request`
    # straight from the in-memory object with only a capacity check
    # (can_ever_be_matched()), no store read at all. That's not a rare
    # path either: it's the ordinary case any time scoring just doesn't
    # find a match (first request of the evening, or nothing nearby yet).
    # Without a recheck there, a poster who cancels their own request in
    # that exact window gets it silently re-pooled anyway -- the store
    # correctly reads CANCELLED, but self._unmatched still gains the
    # stale, in-memory-OPEN object, resurrecting a cancelled request back
    # into live contention for a future match.
    session_factory = make_session_factory()
    store = RequestStore(session_factory)
    engine = MatchingEngine(store=store)

    incoming = _store_backed_request(
        "rider-no-candidate-cancel-race", 38.8462, -77.3064
    )
    store.add(incoming)
    # Pool starts empty on purpose: this reproduces the ordinary
    # "nothing to match against yet" case, not best_candidate's own
    # cancel race (already covered above).
    assert engine._unmatched == []

    reached = threading.Event()
    release = threading.Event()
    real_candidates_for = engine_module.candidates_for

    def pausing_candidates_for(*args, **kwargs):
        result = real_candidates_for(*args, **kwargs)
        if not reached.is_set():
            reached.set()
            release.wait(timeout=5)
        return result

    monkeypatch.setattr(engine_module, "candidates_for", pausing_candidates_for)

    result: dict = {}

    def run_on_new_request():
        try:
            result["matches"] = engine.on_new_request(incoming)
        except Exception as exc:  # pragma: no cover -- only hit pre-fix
            result["exception"] = exc

    worker = threading.Thread(target=run_on_new_request)
    worker.start()
    assert reached.wait(timeout=5), "on_new_request never reached candidate lookup"

    # Mirrors router.py's cancel_request() exactly -- the poster cancelling
    # their own still-unpooled request from a real second thread, in the
    # window between "no candidate found" and this call's own decision to
    # pool it.
    fresh_incoming = store.get(incoming.id)
    fresh_incoming.status = RequestStatus.CANCELLED
    fresh_incoming.status_changed_at = datetime.utcnow()
    store.save(fresh_incoming)

    release.set()
    worker.join(timeout=5)

    assert "exception" not in result, (
        f"on_new_request raised: {result.get('exception')!r}"
    )
    assert result["matches"] == []
    assert store.get(incoming.id).status == RequestStatus.CANCELLED
    # The actual regression: a request the store correctly has as
    # CANCELLED must not be sitting in the live pool at all.
    assert not any(r.id == incoming.id for r in engine._unmatched)


@pytest.mark.asyncio
async def test_run_forever_does_not_match_a_request_cancelled_while_still_queued():
    # TASKS.md #15's acceptance criterion is "a cancelled request can't
    # win a later match" -- test_a_cancelled_pooled_request_cannot_win_a_
    # later_match_slot above covers that for a request already sitting in
    # self._unmatched, which is all remove_from_pool() (called by
    # router.py's cancel_request()) can reach. This covers the gap right
    # next to it: a request can also be cancelled while it's still
    # sitting in `incoming`, queued by submit() but not yet drained by
    # this loop -- remove_from_pool() is a no-op for it (it was never
    # pooled), and the object sitting in `incoming` is a different Python
    # instance than the fresh one store.get()/cancel_request() mutated, so
    # its in-memory .status is still OPEN. Confirmed this was real, not
    # theoretical, before the fix in run_forever() that re-checks the
    # store: without it, this test's rider-a came back MATCHED, with its
    # CANCELLED status silently overwritten.
    session_factory = make_session_factory()
    store = RequestStore(session_factory)
    engine = MatchingEngine(store=store)

    rider_a = _store_backed_request("rider-cancel-race-a", 38.8462, -77.3064)
    rider_b = _store_backed_request("rider-cancel-race-b", 38.8500, -77.3100)
    store.add(rider_a)
    store.add(rider_b)

    worker = asyncio.create_task(engine.run_forever())
    try:
        await engine.submit(rider_a)

        # Mirrors router.py's cancel_request(): a fresh copy, not the
        # object just submitted, gets flipped to CANCELLED and saved,
        # then dropped from the pool (a no-op -- it isn't pooled yet).
        fresh_a = store.get(rider_a.id)
        fresh_a.status = RequestStatus.CANCELLED
        fresh_a.status_changed_at = datetime.utcnow()
        store.save(fresh_a)
        engine.remove_from_pool(rider_a.id)

        await engine.submit(rider_b)
        await engine.incoming.join()
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker

    assert store.get(rider_a.id).status == RequestStatus.CANCELLED
    assert store.get(rider_a.id).matched_with is None
    assert store.get(rider_b.id).status == RequestStatus.OPEN


@pytest.mark.asyncio
async def test_run_forever_does_not_block_the_event_loop_on_a_slow_store_call():
    # run_forever() is a single async task on the process's one event
    # loop, and it used to call self._store.get() (its own pre-check) and
    # self.on_new_request() (which makes several more self._store.get()/
    # save_pair_if_both_open() calls internally) directly, inline -- real,
    # genuinely blocking Postgres round trips, with nothing handing them
    # off to a thread the way app/router.py's create_request() already
    # does for its own store.add() call (TASKS.md's "Stop POST /requests
    # blocking every other request on a slow DB write" fix). Confirmed
    # this was real, not theoretical, before this fix: monkeypatching
    # RequestStore.get() to block for a fixed, realistic delay and
    # submitting one ordinary request through a real run_forever() task
    # froze a concurrent, unrelated coroutine on the same loop for that
    # entire delay -- not the sub-tick latency it should have seen.
    #
    # Local import: this module's own top-level `time` name is
    # datetime.time (used throughout this file for recurring-schedule
    # fields), not the time module -- aliasing here instead of shadowing
    # that at module scope.
    from time import monotonic as real_monotonic
    from time import sleep as real_sleep

    STORE_DELAY_SECONDS = 0.3

    session_factory = make_session_factory()
    store = RequestStore(session_factory)

    def slow_get(request_id):
        real_sleep(STORE_DELAY_SECONDS)
        return RequestStore.get(store, request_id)

    engine = MatchingEngine(store=store)
    store.get = slow_get  # instance-level override, real store.get() underneath

    max_tick_gap = {"value": 0.0}

    async def ticker() -> None:
        # A trivial, unrelated coroutine on the *same* event loop --
        # standing in for every other WebSocket's own message-forwarding
        # loop and every other request this one process ever has to
        # serve concurrently with the matching pipeline.
        while True:
            tick_start = real_monotonic()
            await asyncio.sleep(0.01)
            gap = real_monotonic() - tick_start
            if gap > max_tick_gap["value"]:
                max_tick_gap["value"] = gap

    worker = asyncio.create_task(engine.run_forever())
    ticker_task = asyncio.create_task(ticker())
    try:
        # Give both tasks a real chance to actually start running (and the
        # ticker a chance to get into its own `await asyncio.sleep(0.01)`)
        # before submitting -- engine.submit() on an empty, unbounded
        # asyncio.Queue never actually suspends, so without this, nothing
        # here hands control back to the scheduler early enough for either
        # task to run even once before this test's own await on
        # incoming.join() resolves.
        await asyncio.sleep(0.02)
        await engine.submit(
            _store_backed_request("rider-slow-store", 38.8462, -77.3064)
        )
        await engine.incoming.join()
        # join() resolving only means run_forever() called task_done() --
        # if the blocking call already pushed the ticker's own pending
        # asyncio.sleep(0.01) well past its deadline, that overdue wakeup
        # still has to actually run (and record its own gap) before this
        # test tears anything down, or it's lost to the cancel() below
        # without ever being observed.
        await asyncio.sleep(0.05)
    finally:
        worker.cancel()
        ticker_task.cancel()
        for task in (worker, ticker_task):
            with contextlib.suppress(asyncio.CancelledError):
                await task

    # A tick that actually took anywhere near STORE_DELAY_SECONDS means
    # the loop was frozen solid for that stretch -- store.get() ran
    # in-line on this task instead of a worker thread. An un-frozen loop
    # only ever sees ordinary scheduling jitter, nowhere close to it.
    assert max_tick_gap["value"] < STORE_DELAY_SECONDS / 2, (
        f"an unrelated coroutine on the same event loop stalled for "
        f"{max_tick_gap['value']:.3f}s while run_forever() called the "
        f"store -- the event loop was blocked, not just busy"
    )
