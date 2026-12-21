"""Greedy batch matching engine.

Design: docs/MATCHING_ALGORITHM.md's "Grouping" section, baseline pass --
"sort candidate pairs by score descending, assign greedily while
respecting capacity, no backtracking." Groups larger than 2 are that
doc's explicit "upgrade, if time allows" phase (min-cost assignment /
local search) and aren't built here; match_batch() only ever produces
pairs, which is why MatchGroup.request_ids is always length 2 for now
even though the schema allows more.

Build order (TASKS.md): bucketing (#2) -> scoring (#3) -> this file (#4),
plus incremental matching (#5) below.
"""

import asyncio
import logging
import threading
from datetime import datetime
from typing import TYPE_CHECKING, Optional
from uuid import UUID

from app.matching.bucketing import build_indexes, candidate_groups, candidates_for
from app.matching.scoring import (
    can_ever_be_matched,
    capacity_fits,
    compatibility_score,
    directional_score,
    expand_schedule,
    explain_match,
    is_expired,
    temporal_score,
)
from app.schemas import (
    MatchGroup,
    OneOffSchedule,
    RecurringSchedule,
    RequestStatus,
    RideRequest,
)

if TYPE_CHECKING:
    from app.store import RequestStore

logger = logging.getLogger(__name__)


def _instances_for_pair(
    schedule: "OneOffSchedule | RecurringSchedule",
    other_schedule: "OneOffSchedule | RecurringSchedule",
) -> list[OneOffSchedule]:
    """expand_schedule()'s own `reference_date` defaults to today, which
    only ever reaches the *nearest* upcoming occurrence of each weekday
    (0-6 days out) -- correct for RecurringSchedule-vs-RecurringSchedule
    (both sides anchor to the same "today", so a shared weekday's
    instances land on the same calendar date and only the time-of-day
    actually matters), but wrong for RecurringSchedule-vs-OneOffSchedule:
    a one-off rider's own date can be arbitrarily far in the future
    (nothing in OneOffSchedule bounds how far ahead earliest_departure/
    latest_departure can be), and "today" has no relation to it at all.

    Confirmed this was real, not theoretical, with a live script before
    this fix: a recurring commuter ("every Monday, 9:00-9:30") pooled via
    on_new_request(), then a one-off rider posting for a Monday *three
    weeks out* at the same origin/destination with an overlapping time
    window (9:05-9:20) -- a textbook match on every other dimension --
    never matched. expand_schedule(candidate.schedule) (the recurring
    side) always anchored to today's real date, so it only ever produced
    *this* week's Monday, not the one three weeks out the one-off rider
    actually asked for; temporal_score() saw two different calendar dates
    and scored 0.0 overlap no matter how good the rest of the score was.
    The same gap exists for any one-off request dated beyond the
    recurring side's single nearest occurrence, which is the common case
    for a weekly commuter and a rider planning more than a few days
    ahead -- not a rare edge case.

    Fix: when scoring a RecurringSchedule against a OneOffSchedule,
    anchor the recurring side's expansion at the one-off side's own
    date(s) instead of "today", so a shared weekday's instance lands
    exactly where the one-off rider actually needs it, however far out
    that is. Anchors at both earliest_departure's and latest_departure's
    own dates (usually the same day, so no extra work in the common case)
    so a one-off window that happens to straddle midnight doesn't miss
    the weekday on the later side of it either. Leaves
    RecurringSchedule-vs-RecurringSchedule and the one-off side itself
    (already a concrete date, nothing to anchor) exactly as before.
    """
    if isinstance(schedule, RecurringSchedule) and isinstance(
        other_schedule, OneOffSchedule
    ):
        anchor_dates = {
            other_schedule.earliest_departure.date(),
            other_schedule.latest_departure.date(),
        }
        instances: list[OneOffSchedule] = []
        for anchor_date in anchor_dates:
            instances.extend(expand_schedule(schedule, reference_date=anchor_date))
        return instances
    return expand_schedule(schedule)


# A typical sedan's usable passenger capacity for a shared ride -- the
# "vehicle/trip capacity" docs/MATCHING_ALGORITHM.md's hard constraint
# refers to. There's no separate driver/vehicle entity in this rider-to-
# rider pooling model (that's the unrelated dispatch side-module), so this
# stands in for "how many people can realistically share one car." Named/
# tunable like scoring.py's weights, not a magic number.
DEFAULT_VEHICLE_CAPACITY = 4

# Below this, two requests' origin->destination bearings differ by more
# than 90 degrees -- headed different enough ways that no amount of
# spatial/temporal closeness makes them a real match (docs/
# MATCHING_ALGORITHM.md's "opposite direction" false-positive). Treated as
# a hard cutoff alongside capacity, not folded into the weighted score, so
# a pair can't buy its way past it with a tight time window.
MIN_DIRECTIONAL_SCORE = 0.5

# A window pair that doesn't overlap at all (temporal_score == 0 -- see
# scoring.temporal_score) isn't a real match no matter how good the
# spatial/directional fit is -- two riders leaving 13 hours apart on the
# same corridor were still getting matched before this cutoff existed,
# since WEIGHT_SPATIAL + WEIGHT_DIRECTIONAL (0.75) alone was enough to
# clear a greedy "best available" slot with zero time compatibility.
# Same hard-cutoff pattern as MIN_DIRECTIONAL_SCORE just above -- the
# weighted compatibility_score wasn't enough to reject this on its own,
# the same way it wasn't enough to reject an opposite-direction pair.
MIN_TEMPORAL_SCORE = 0.0


class MatchingEngine:
    def __init__(
        self,
        vehicle_capacity: int = DEFAULT_VEHICLE_CAPACITY,
        store: Optional["RequestStore"] = None,
    ) -> None:
        self._unmatched: list[RideRequest] = []
        # Guards every read-modify-write of self._unmatched (the prune-and-
        # rebuild at the top of on_new_request(), the append/remove calls
        # further down, and remove_from_pool()). on_new_request() runs on
        # this engine's single asyncio event loop (run_forever()'s own
        # task), but POST /requests/{id}/cancel's cancel_request()
        # (app/router.py) is a sync FastAPI route -- Starlette dispatches
        # those to a real threadpool worker, a genuinely different OS
        # thread, and it calls remove_from_pool() directly and
        # synchronously from there, with nothing serializing it against
        # whatever this engine's own event-loop thread is doing to the
        # same list at that exact moment.
        #
        # Without this lock, the prune step's `self._unmatched = [r for r
        # in self._unmatched if ...]` -- a read-then-write that takes real
        # wall-clock time over a real pool, not one atomic step -- can
        # start iterating a snapshot of the list, have a concurrent
        # remove_from_pool() call (on the other thread) read that same
        # snapshot, remove its target, and write the result back first,
        # and then have the prune step finish and write *its* result back
        # on top -- built from the stale snapshot that still included the
        # just-cancelled request, silently undoing the removal and putting
        # a request its own poster already got a 200 for cancelling right
        # back into live contention for a future match. Confirmed real,
        # not theoretical, with a deterministic reproduction before this
        # fix (tests/test_engine.py's
        # test_on_new_request_does_not_resurrect_a_request_cancelled_mid_prune):
        # pausing the prune step's own predicate mid-iteration (standing in
        # for a real thread-scheduler preemption, same technique the
        # other store-backed races in this file already use), running a
        # real remove_from_pool() to completion in that exact window, then
        # letting the prune step resume -- the cancelled request was back
        # in self._unmatched afterward, with nothing having reverted the
        # removal on purpose.
        #
        # This doesn't by itself risk corrupting a stored match: on_new_request()
        # already rechecks the store (not this in-memory list) right before
        # ever committing a match, so a resurrected-but-actually-cancelled
        # pool entry can still only ever be caught and dropped there, never
        # silently matched for real. But a resurrected entry that's never
        # caught that way either (nothing else ever matches it, e.g. a
        # cancelled RecurringSchedule, which never expires on its own) sits
        # in this pool, rescored against every future candidate, for the
        # rest of the process's life -- the same unbounded-growth-over-a-
        # real-reachable-path shape as every other self._unmatched leak
        # already fixed in this file (expired members, capacity-impossible
        # members), just reached by a genuine data race instead of a
        # missing check. A plain threading.Lock (not asyncio.Lock) is what
        # actually closes this: the hazard is between a real OS thread and
        # this engine's own event-loop thread, the same shape
        # app/geocoding.py's own rate-limit lock already guards against for
        # a different piece of shared state.
        self._unmatched_lock = threading.Lock()
        self.vehicle_capacity = vehicle_capacity
        # Optional (TASKS.md #9): when set, persists a request's status/
        # matched_with the moment this engine flips them, so a match
        # survives a restart the same way the original open request does.
        # None everywhere the engine's own tests construct it directly --
        # no store, no persistence, same in-memory-only behavior as before.
        self._store = store
        # The real-time pipeline docs/MATCHING_ALGORITHM.md describes:
        # requests trickle in via `incoming` (fed by submit(), drained by
        # run_forever()), and each resulting match is published to every
        # subscribe()'d queue -- TASKS.md #6's WebSocket -- to read.
        self.incoming: "asyncio.Queue[RideRequest]" = asyncio.Queue()
        # Real fan-out for TASKS.md #12: a single shared queue only lets one
        # reader ever drain a given match (a second simultaneous WS
        # connection would just starve, per the gap router.py's own
        # docstring used to flag). Each subscribe() call hands out an
        # independent queue that run_forever() feeds, so N connected
        # clients each get a copy of every match, not N-1 of them starving.
        #
        # This used to be a single `self.matches` queue, kept alongside
        # `_subscribers` once task 12 introduced the latter -- but nothing
        # in this app's actual request path ever reads `self.matches`:
        # app/router.py's stream_matches() only ever reads from a
        # subscribe()'d queue (the whole point of task 12's fix), and
        # app/simulate.py stopped reading it even earlier, once its own
        # single-global-connection approach turned out to be a real
        # privacy leak and got replaced with one real WebSocket connection
        # per posted request (see simulate.py's own docstring). That left
        # `self.matches` with no consumer anywhere outside this module's
        # own tests, while run_forever() kept `put()`ing every match onto
        # it regardless, for the life of the process. Confirmed this was
        # real, not theoretical, with a live script before this fix: ran
        # 200 ordinary, compatible request pairs through a real engine with
        # no WebSocket ever connected (the actual shape of a long-running
        # deployed process between individual matches, not a contrived
        # setup) -- `engine.matches.qsize()` came back 200, growing by one
        # for every match made, exactly the kind of unbounded,
        # never-collected growth over a real reachable path SCOPE.md's
        # ~1,000-person real deployment (not a one-off demo process) would
        # hit for as long as it stayed up. Dropping the dead queue entirely
        # (not just draining it somewhere) removes the leak at the source;
        # `subscribe()`'s own per-connection queues are already bounded by
        # the connection's own lifetime (stream_matches()'s own
        # unsubscribe() in its `finally`), so there's nothing else here
        # that grows without a real consumer to match it.
        self._subscribers: list["asyncio.Queue[MatchGroup]"] = []

    def match_batch(self, requests: list[RideRequest]) -> list[MatchGroup]:
        """Score every bucketed candidate pair once, sort descending, then
        assign greedily (no backtracking): the first, highest-scoring pair
        for each request wins, and both requests drop out of consideration
        for the rest of this pass. Flips both requests' `status` to
        `matched` in place -- the only place a batch run does that."""
        # A still-OPEN request whose one-off window has already passed
        # (TASKS.md #14, scoring.is_expired) is unmatchable -- it displays
        # as `expired` (app/privacy.py's to_public()) and shouldn't win a
        # slot a still-live request could use.
        open_requests = [
            r for r in requests if r.status == RequestStatus.OPEN and not is_expired(r)
        ]
        by_id = {r.id: r for r in open_requests}
        candidates = candidate_groups(open_requests)

        scored_pairs: list[
            tuple[float, UUID, UUID, OneOffSchedule, OneOffSchedule]
        ] = []
        seen_pairs: set[frozenset[UUID]] = set()
        for request in open_requests:
            for candidate in candidates[request.id]:
                pair_key = frozenset((request.id, candidate.id))
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)

                if not capacity_fits(request, candidate, self.vehicle_capacity):
                    continue
                if directional_score(request, candidate) < MIN_DIRECTIONAL_SCORE:
                    continue

                # Anchored per-pair, not once per `request` -- see
                # _instances_for_pair()'s own docstring for why a
                # recurring side's expansion has to depend on which
                # specific one-off date (if any) it's being compared
                # against, not just "today".
                windows_a = _instances_for_pair(request.schedule, candidate.schedule)
                windows_b = _instances_for_pair(candidate.schedule, request.schedule)
                # Track which window pair actually produced the best score,
                # not just the score itself -- explain_match() below needs
                # the real overlapping windows, not an arbitrary one.
                best_score, best_window_a, best_window_b = None, None, None
                for window_a in windows_a:
                    for window_b in windows_b:
                        # A window pair with no actual overlap isn't a real
                        # match candidate at all (MIN_TEMPORAL_SCORE above),
                        # regardless of how good the rest of the score is.
                        if temporal_score(window_a, window_b) <= MIN_TEMPORAL_SCORE:
                            continue
                        score = compatibility_score(
                            request, candidate, window_a, window_b
                        )
                        if best_score is None or score > best_score:
                            best_score, best_window_a, best_window_b = (
                                score,
                                window_a,
                                window_b,
                            )
                if best_score is None:
                    continue
                scored_pairs.append(
                    (best_score, request.id, candidate.id, best_window_a, best_window_b)
                )

        scored_pairs.sort(key=lambda scored: scored[0], reverse=True)

        matched_ids: set[UUID] = set()
        matches: list[MatchGroup] = []
        for score, a_id, b_id, window_a, window_b in scored_pairs:
            if a_id in matched_ids or b_id in matched_ids:
                continue
            matched_ids.add(a_id)
            matched_ids.add(b_id)
            matched_at = datetime.utcnow()
            by_id[a_id].status = RequestStatus.MATCHED
            by_id[b_id].status = RequestStatus.MATCHED
            by_id[a_id].matched_with = b_id
            by_id[b_id].matched_with = a_id
            # TASKS.md #17 needs to know *when* a request became
            # unmatchable, not just that it did -- this is what
            # app.retention.terminal_at() reads for a MATCHED request.
            by_id[a_id].status_changed_at = matched_at
            by_id[b_id].status_changed_at = matched_at
            if self._store is not None:
                self._store.save(by_id[a_id])
                self._store.save(by_id[b_id])
            matches.append(
                MatchGroup(
                    request_ids=[a_id, b_id],
                    score=score,
                    reason=explain_match(by_id[a_id], by_id[b_id], window_a, window_b),
                )
            )
        return matches

    def on_new_request(self, request: RideRequest) -> list[MatchGroup]:
        """Incremental counterpart to match_batch(): scores `request`
        against only its own H3 neighborhood within the running
        self._unmatched pool (bucketing.candidates_for over just that
        pool, not the full open-request set) -- "new request -> re-run
        bucketing/scoring only against relevant existing unmatched
        requests," per docs/MATCHING_ALGORITHM.md's real-time section.

        A new request can match at most one existing one, so this returns
        a list of zero or one MatchGroup (list, not Optional, to keep the
        same return shape as match_batch()). On a match, both requests'
        status flips to `matched` and the matched candidate leaves
        self._unmatched; otherwise `request` joins the pool for future
        calls to match against.
        """
        # A pool member's one-off window can pass while it's just sitting in
        # self._unmatched waiting for a candidate that never arrives -- the
        # loop below already skips a candidate that's expired by the time
        # it's scored (is_expired(candidate), next to the comment just
        # below), but that only means it's never *matched*, not that it
        # ever leaves the pool. Nothing else here ever drops it either:
        # remove_from_pool() only runs on a cancel, and candidates_for()'s
        # bucketing has no reason to ever visit a cell with nothing left
        # nearby. Left alone, every expired request a real user ever
        # posts-and-never-matches sits in this list for the rest of the
        # process's life, making self._unmatched (and the bucketing index
        # rebuilt from it on every single call) grow without bound for as
        # long as the app actually runs -- exactly the kind of thing SCOPE.md's
        # real, ~1,000-person deployment would hit daily, not a one-off edge
        # case. Confirmed this was real, not theoretical, with a live script
        # before writing this fix: pooled a one-off request whose window was
        # about to pass (no candidate yet, so on_new_request() pooled it),
        # waited for real wall-clock time to carry it past that window, then
        # ran a second, unrelated request through on_new_request() -- the
        # first request was still sitting in self._unmatched afterward,
        # confirmed expired, with nothing anywhere having ever removed it.
        # Fix: prune every expired member out of the pool at the start of
        # every incremental call, before it's used for anything -- cheap
        # (the pool only ever holds genuinely still-open, not-yet-expired
        # requests as a result, so this stays bounded by real demand, not by
        # how long the process has been running) and needs no separate
        # cron/background sweep, consistent with TASKS.md #14's own "no
        # cron job, compute it live" posture for expiry elsewhere.
        #
        # Same unbounded-pool shape, different trigger: a request whose own
        # seats_needed already leaves no room for even the smallest possible
        # partner (can_ever_be_matched(), app/matching/scoring.py) can never
        # win a match no matter how long it waits or who else shows up --
        # capacity_fits() depends only on the two seat counts, never on
        # location/time, so nothing about a future arrival changes the
        # answer. Unlike an expired one-off request, this one has no window
        # to pass either: a RecurringSchedule never expires
        # (scoring.is_expired() always returns False for one), so without
        # this check a party that fills the whole vehicle alone -- SCOPE.md's
        # own "a friend posting on behalf of a couple of others," just taken
        # to DEFAULT_VEHICLE_CAPACITY's own limit -- would sit in
        # self._unmatched for the rest of the process's life the moment it's
        # posted as a recurring request, growing the pool (and the bucketing
        # index rebuilt from it on every single call) by one permanently
        # stuck entry per such request, for as long as the app runs.
        # Confirmed real, not theoretical, with a live script before this
        # fix: posted one recurring request with seats_needed ==
        # DEFAULT_VEHICLE_CAPACITY (4), then ran 50 unrelated,
        # mutually-compatible requests through on_new_request() one at a
        # time -- every one of those 50 paired off and left the pool
        # normally, but the seats_needed=4 request was still sitting in
        # self._unmatched afterward, with nothing anywhere having ever
        # touched it.
        with self._unmatched_lock:
            if self._unmatched:
                self._unmatched = [
                    r
                    for r in self._unmatched
                    if not is_expired(r)
                    and can_ever_be_matched(r, self.vehicle_capacity)
                ]

        # Same expiry gate as match_batch(): an already-expired request
        # (TASKS.md #14) never joins the pool or wins a match, and an
        # existing pool member that's since expired while waiting is
        # skipped as a candidate rather than matched against.
        if request.status != RequestStatus.OPEN or is_expired(request):
            return []

        origin_index, destination_index = build_indexes(self._unmatched)
        candidates = candidates_for(request, origin_index, destination_index)

        best_score: Optional[float] = None
        best_candidate: Optional[RideRequest] = None
        best_window_new: Optional[OneOffSchedule] = None
        best_window_existing: Optional[OneOffSchedule] = None
        for candidate in candidates:
            if is_expired(candidate):
                continue
            if not capacity_fits(request, candidate, self.vehicle_capacity):
                continue
            if directional_score(request, candidate) < MIN_DIRECTIONAL_SCORE:
                continue
            # Anchored per-pair, not once per incoming `request` -- see
            # _instances_for_pair()'s own docstring for why a recurring
            # side's expansion has to depend on which specific one-off
            # date (if any) it's being compared against, not just "today".
            windows_new = _instances_for_pair(request.schedule, candidate.schedule)
            windows_existing = _instances_for_pair(candidate.schedule, request.schedule)
            for window_a in windows_new:
                for window_b in windows_existing:
                    # Same hard cutoff as match_batch() above -- a window
                    # pair with no actual overlap isn't a real candidate.
                    if temporal_score(window_a, window_b) <= MIN_TEMPORAL_SCORE:
                        continue
                    score = compatibility_score(request, candidate, window_a, window_b)
                    if best_score is None or score > best_score:
                        best_score, best_candidate = score, candidate
                        best_window_new, best_window_existing = window_a, window_b

        if best_candidate is None:
            # Don't pool a request that can never be matched by anyone,
            # however small (can_ever_be_matched(), same reasoning as the
            # prune step above) -- it would otherwise sit here forever for
            # exactly the reason that prune step exists to fix, just
            # starting from the very first call that ever sees it instead
            # of a later one.
            #
            # Same concurrent-cancel race as the two rechecks further down
            # this function (best_candidate's and request's, around line
            # 460 and line 500) -- POST /requests/{id}/cancel runs on its
            # own threadpool worker while this scoring loop above was
            # running on the event loop, so `request`'s own poster can
            # cancel it for real before this branch ever runs. Scoring
            # found no candidate here, which is the ordinary case (first
            # request of the evening, or nothing nearby yet), not an edge
            # case -- so this is the common path, not a rare one. Without
            # this recheck, a cancel that already got a 200 back got
            # silently reverted: `request`'s in-memory `.status` is still
            # whatever it was when scoring started (never mutated by this
            # branch), so it got pooled as OPEN anyway, resurrecting a
            # cancelled request back into live contention for a future
            # match. Confirmed real, not theoretical, the same way the
            # other two rechecks in this function were: pausing
            # can_ever_be_matched() mid-call, cancelling `request` for real
            # (the actual cancel_request() sequence) from another thread in
            # that exact window, then letting this branch resume -- the
            # store correctly read CANCELLED afterward, but
            # self._unmatched still gained the stale, in-memory-OPEN
            # object. Fix: recheck the store and pool the fresh copy, same
            # pattern as every other re-pooling site in this function.
            current_request = request
            if self._store is not None:
                current_request = self._store.get(request.id)
                if (
                    current_request is None
                    or current_request.status != RequestStatus.OPEN
                ):
                    return []
            if can_ever_be_matched(current_request, self.vehicle_capacity):
                with self._unmatched_lock:
                    self._unmatched.append(current_request)
            return []

        # best_candidate came from the self._unmatched pool read above, but
        # scoring it took a while (every candidate in the bucket, every
        # window pair) with nothing holding this up -- and
        # POST /requests/{id}/cancel's cancel_request() (app/router.py) is a
        # sync FastAPI route, which Starlette runs on a threadpool worker,
        # not this event loop, so it can run its own store.save(CANCELLED)
        # + remove_from_pool() for this exact best_candidate at any point
        # during that scoring. Without this recheck, the code below would
        # still flip best_candidate back to MATCHED and store.save() it --
        # silently reverting a cancel the poster already got a 200 for, and
        # self._unmatched.remove(best_candidate) right after would raise
        # ValueError, since remove_from_pool() already dropped it. Confirmed
        # this was real, not theoretical: a script that pauses
        # on_new_request() mid-scoring (monkeypatching this module's
        # compatibility_score), runs the real cancel_request() sequence
        # against best_candidate from another thread in that window, then
        # lets scoring finish -- without this check, best_candidate's
        # stored status came back MATCHED (not CANCELLED) and
        # self._unmatched.remove() raised.
        if self._store is not None:
            current_candidate = self._store.get(best_candidate.id)
            if (
                current_candidate is not None
                and current_candidate.status != RequestStatus.OPEN
            ):
                with self._unmatched_lock:
                    self._unmatched = [
                        r for r in self._unmatched if r.id != best_candidate.id
                    ]
                # `request` can just as easily have been cancelled by its
                # own poster during this same scoring window -- the recheck
                # a few lines below exists for exactly that, but this
                # branch returns before ever reaching it, so it has to be
                # repeated here. Without this, a `request` that's actually
                # CANCELLED in the store got re-pooled anyway, with its
                # in-memory `.status` left at whatever it was before this
                # call touched it (still OPEN -- this branch returns before
                # the match-commit mutation below ever runs), silently
                # contradicting the store. Use current_request (the fresh
                # copy this exact check just fetched and confirmed OPEN),
                # not the stale `request`, same as every other re-pooling
                # site in this function already does.
                current_request = self._store.get(request.id)
                if (
                    current_request is not None
                    and current_request.status == RequestStatus.OPEN
                    and can_ever_be_matched(current_request, self.vehicle_capacity)
                ):
                    with self._unmatched_lock:
                        self._unmatched.append(current_request)
                return []

        # Same race, the other side of the pair: `request` itself (not yet
        # pooled -- it's just a local variable at this point, so
        # remove_from_pool() can't reach it either) can just as easily get
        # cancelled by its own poster during the exact same scoring window.
        # Without this recheck, a cancel that already got a 200 back would
        # get silently reverted to MATCHED below, the same bug as
        # best_candidate's case above, just on the incoming side instead of
        # the pooled side. Confirmed this was real, not theoretical, the
        # same way: pausing on_new_request() mid-scoring and running the
        # real cancel sequence against `request` (not best_candidate) from
        # another thread in that window -- without this check, `request`'s
        # stored status came back MATCHED, not CANCELLED.
        if self._store is not None:
            current_request = self._store.get(request.id)
            if (
                current_request is not None
                and current_request.status != RequestStatus.OPEN
            ):
                return []

        matched_at = datetime.utcnow()
        request.status = RequestStatus.MATCHED
        best_candidate.status = RequestStatus.MATCHED
        request.matched_with = best_candidate.id
        best_candidate.matched_with = request.id
        request.status_changed_at = matched_at
        best_candidate.status_changed_at = matched_at
        if self._store is not None:
            # The two rechecks just above narrow the gap a concurrent cancel
            # can land in, but "recheck, then write" always leaves some
            # nonzero gap between the recheck returning and the write itself
            # landing -- save_pair_if_both_open() closes that last sliver by
            # making the pair's write atomic (both sides or neither), instead
            # of the two separate save() calls this used to be. See its own
            # docstring (app/store.py) for the live reproduction that
            # confirmed the gap was real: a cancel landing here used to get
            # silently reverted to MATCHED, and then crash this call with an
            # unhandled ValueError on top of it.
            if not self._store.save_pair_if_both_open(request, best_candidate):
                # Lost a real race to a concurrent cancel of either side in
                # that last sliver. best_candidate is untouched in
                # self._unmatched (only removed below, on confirmed success)
                # -- if it's the side that's still genuinely OPEN, it's
                # already right where it needs to be, no action needed. If
                # it's the side that got cancelled, drop the now-stale entry
                # instead of leaving it pooled forever. `request` was never
                # pooled either way, so it only rejoins the pool if it's
                # still open and still matchable (can_ever_be_matched(), same
                # reasoning as every other place this engine decides whether
                # pooling something is worth doing at all).
                current_candidate = self._store.get(best_candidate.id)
                if (
                    current_candidate is None
                    or current_candidate.status != RequestStatus.OPEN
                ):
                    with self._unmatched_lock:
                        self._unmatched = [
                            r for r in self._unmatched if r.id != best_candidate.id
                        ]
                current_request = self._store.get(request.id)
                if (
                    current_request is not None
                    and current_request.status == RequestStatus.OPEN
                    and can_ever_be_matched(current_request, self.vehicle_capacity)
                ):
                    # current_request, not request: `request` is the exact
                    # same object this function already mutated to MATCHED
                    # a few lines up (its own `request.status =
                    # RequestStatus.MATCHED` / `request.matched_with =
                    # best_candidate.id` above) -- re-pooling it as-is
                    # leaves a request that's genuinely still OPEN (the
                    # condition just checked) sitting in self._unmatched
                    # with status=MATCHED and matched_with pointing at the
                    # now-cancelled best_candidate, even though the stored
                    # row is correctly OPEN. Every write path that later
                    # reads this exact pool entry re-derives status/
                    # matched_with from scratch before persisting (this
                    # same function's own match-commit block a few lines
                    # down), so nothing currently reads the stale fields
                    # incorrectly -- but that's incidental, not something
                    # this code should rely on, and it breaks the
                    # invariant this file's own comments elsewhere assume
                    # ("best_candidate is untouched in self._unmatched",
                    # just above). current_request is the fresh copy this
                    # exact check already fetched and confirmed OPEN --
                    # using it instead keeps every pool member's in-memory
                    # fields consistent with what's actually stored, same
                    # as current_candidate's own fresh-object handling
                    # just above.
                    with self._unmatched_lock:
                        self._unmatched.append(current_request)
                return []
        with self._unmatched_lock:
            self._unmatched.remove(best_candidate)
        return [
            MatchGroup(
                request_ids=[request.id, best_candidate.id],
                score=best_score,
                reason=explain_match(
                    request, best_candidate, best_window_new, best_window_existing
                ),
            )
        ]

    async def submit(self, request: RideRequest) -> None:
        """Queue-side entry point for a request arriving in real time --
        puts it on `incoming` for run_forever() to pick up."""
        await self.incoming.put(request)

    def remove_from_pool(self, request_id: UUID) -> None:
        """Drops `request_id` from self._unmatched if it's sitting there
        (TASKS.md #15's cancel path): store.get() hands the cancel endpoint
        a fresh RideRequest instance built from the DB row, not the same
        object this pool holds, so flipping that fresh copy's status alone
        wouldn't stop a still-pooled request from winning a future match --
        this is what actually does. A no-op if the request was never
        pooled (already matched, or still sitting in `incoming`).

        Called directly from POST /requests/{id}/cancel -- a sync route
        Starlette runs on a real threadpool worker, a different OS thread
        than the one this engine's own on_new_request()/run_forever() runs
        on -- so this shares self._unmatched_lock with every other mutation
        of self._unmatched instead of racing them. See that lock's own
        docstring (__init__) for the real interleaving this closes."""
        with self._unmatched_lock:
            self._unmatched = [r for r in self._unmatched if r.id != request_id]

    def pool_ids(self) -> set[UUID]:
        """The id of every request currently sitting in self._unmatched --
        a read-only snapshot for a caller that needs to know what's
        already pooled without reaching into this engine's own internals
        directly. app/matcher_main.py's periodic reconciliation sweep
        (docs/BUILD_PLAN.md's Phase 3) is the only caller today: it needs
        to skip anything already pooled rather than re-running
        on_new_request() on a request this engine is already tracking."""
        with self._unmatched_lock:
            return {r.id for r in self._unmatched}

    def subscribe(self) -> "asyncio.Queue[MatchGroup]":
        """Registers a new queue that receives a copy of every future match
        -- call this once per WebSocket connection (TASKS.md #12 needs two
        simultaneous tabs to both see the same match) and unsubscribe()
        when that connection closes."""
        queue: "asyncio.Queue[MatchGroup]" = asyncio.Queue()
        self._subscribers.append(queue)
        return queue

    def unsubscribe(self, queue: "asyncio.Queue[MatchGroup]") -> None:
        self._subscribers.remove(queue)

    async def publish(self, match: MatchGroup) -> None:
        """Fans `match` out to every subscribe()'d queue -- the one piece
        of run_forever()'s loop (below) that a caller outside this engine
        also needs: app/live_matching.py's relay task calls this directly
        for a match the *matcher* process found (docs/BUILD_PLAN.md's
        Phase 3, MATCHER_MODE=external), which never ran through this
        engine's own on_new_request()/run_forever() at all, just the
        fan-out. run_forever() itself calls this too, so there's exactly
        one place that iterates self._subscribers, not two copies of the
        same loop to keep in sync."""
        for subscriber in self._subscribers:
            await subscriber.put(match)

    async def run_forever(self) -> None:
        """Drain `incoming` one request at a time, running each through
        on_new_request() (never a full recompute) and publishing any
        resulting match to every subscribe()'d queue. Runs until cancelled
        -- intended to be launched as a background task, e.g. by TASKS.md
        #6's app startup and by #8's simulator.

        on_new_request() failing for one request (e.g. a transient DB
        error from store.save()) must not take the whole loop down -- this
        task is started once, at app startup, with nothing that restarts
        it, so an unguarded exception here used to propagate out of
        run_forever() entirely and silently end the background task for
        good: every request submitted after that point would just sit in
        `incoming` forever, never matched, with POST /requests still
        returning 201 as if nothing were wrong. Catching broad Exception
        and logging it, instead of letting it escape the loop, keeps the
        pipeline itself alive for every request after the failing one --
        the one request involved in the failure is dropped from this
        pass, not retried.

        Also re-checks the request's status against the store (when one is
        configured) before touching it at all. submit() hands this loop
        the exact RideRequest object POST /requests built, and that object
        sits in `incoming` until this loop gets around to it -- if
        POST /requests/{id}/cancel runs in that window, it mutates a
        *different*, freshly-fetched RideRequest instance (store.get()
        always returns a fresh one) and calls remove_from_pool(), which
        only drops a request that's already in self._unmatched. A request
        still waiting in `incoming` isn't in self._unmatched yet, so
        remove_from_pool() was a no-op for it, and on_new_request() would
        go on to match (and store.save() back to MATCHED) a request the
        store already had as CANCELLED -- confirmed this was real, not
        theoretical, before this fix: submit a request, cancel it via the
        store the same way the cancel endpoint does, then let this loop
        reach it, and the cancelled row came back MATCHED. Treating
        anything that's no longer OPEN in the store as "already handled
        elsewhere" and skipping it closes that gap.

        Both the status re-check above and on_new_request() itself (several
        store.get()/save_pair_if_both_open() calls inside it, e.g. its own
        "store-backed race" rechecks) are genuinely blocking Postgres round
        trips -- but this whole method is a single `async def` task running
        on the process's one event loop (started once by app/main.py's
        lifespan(), nothing else shares this task). app/router.py's
        create_request() already learned this exact lesson for its own
        store.add() call (TASKS.md's "Stop POST /requests blocking every
        other request on a slow DB write" fix) and wraps it in
        asyncio.to_thread() -- but that fix never reached this loop, even
        though every incoming request (not just a rare slow one) passes
        through here on the same shared event loop every open /matches
        WebSocket's own message-forwarding loop and every other coroutine
        in the process also depends on. Confirmed real, not theoretical,
        with a live script before this fix: monkeypatched store.get() to
        block for 1.5s (standing in for an ordinary, if slow, real
        Postgres round trip -- the same technique create_request()'s own
        fix used), submitted one request through a real run_forever() task,
        and measured an unrelated `await asyncio.sleep(0.05)` coroutine
        running concurrently on the same loop -- it actually took 3.02s to
        resume, not ~0.05s, because the loop itself was frozen for the
        full duration of two sequential blocking store.get() calls this
        one request triggered (this method's own pre-check, then
        on_new_request()'s "no candidate found yet" recheck). Every other
        WebSocket connection and every other request in the process stalls
        for that same stretch, on every incoming request -- directly
        contradicting docs/MATCHING_ALGORITHM.md's own stated point about
        this exact pipeline ("this is the detail that proves 'real-time,'
        not polling").
        Fix: hand both the pre-check and on_new_request() itself to a
        worker thread via asyncio.to_thread(), the same fix already applied
        to create_request()'s store.add(), rather than running either
        directly on this task's own event-loop step. on_new_request() stays
        a plain, synchronous method -- its own self._unmatched_lock already
        exists specifically to guard it being called from a real OS thread
        concurrently with the sync cancel_request() route (see that lock's
        own docstring), so running it via to_thread() here is the same
        shape of interleaving that lock was already built for, not a new
        one -- and every direct, synchronous test call to
        engine.on_new_request() elsewhere in this test suite is untouched.
        """
        while True:
            request = await self.incoming.get()
            try:
                if self._store is not None:
                    current = await asyncio.to_thread(self._store.get, request.id)
                    if current is not None and current.status != RequestStatus.OPEN:
                        continue
                matches = await asyncio.to_thread(self.on_new_request, request)
                for match in matches:
                    await self.publish(match)
            except Exception:
                logger.exception(
                    "on_new_request failed for request %s -- dropping it, pipeline stays up",
                    request.id,
                )
            finally:
                self.incoming.task_done()
