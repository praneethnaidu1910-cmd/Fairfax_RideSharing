"""Compatibility scoring for candidate ride-request pairs.

Design: docs/MATCHING_ALGORITHM.md's "Compatibility scoring" section.
Each dimension is its own function so it's testable in isolation; a
weighted sum (compatibility_score) combines the scored dimensions into one
number for the greedy engine (TASKS.md #4) to sort on. Capacity is a hard
constraint per the design doc, not part of that sum -- callers check it
separately with capacity_fits().

Recurring schedules never reach temporal_score()/compatibility_score()
directly: expand_schedule() turns a RecurringSchedule into concrete
OneOffSchedule instances for one calendar week first, so scoring itself
only ever compares one-off windows (this stays a pre-processing step, not
new scoring logic, per TASKS.md #3).
"""

import math
from datetime import date, datetime, timedelta
from typing import Optional, Union

from app.geo import bearing_degrees, haversine_miles
from app.schemas import OneOffSchedule, RecurringSchedule, RideRequest

# Named, tunable weights (docs/MATCHING_ALGORITHM.md: "weighted sum to
# start; each weight is a named, tunable constant... so the tradeoffs are
# explainable"). Sum to 1.0 so compatibility_score stays in 0..1.
WEIGHT_SPATIAL = 0.4
WEIGHT_DIRECTIONAL = 0.35
WEIGHT_TEMPORAL = 0.25

# Beyond this, an origin/destination pair isn't "close enough to share a
# pickup" (SCOPE.md's "1.2mi apart, would walk to a shared pickup" example).
MAX_PICKUP_DISTANCE_MILES = 5.0


def spatial_score(a: RideRequest, b: RideRequest) -> float:
    """Average of normalized origin and destination closeness, 0..1."""
    origin_distance = haversine_miles(
        a.origin.lat, a.origin.lng, b.origin.lat, b.origin.lng
    )
    destination_distance = haversine_miles(
        a.destination.lat, a.destination.lng, b.destination.lat, b.destination.lng
    )
    origin_score = max(0.0, 1 - origin_distance / MAX_PICKUP_DISTANCE_MILES)
    destination_score = max(0.0, 1 - destination_distance / MAX_PICKUP_DISTANCE_MILES)
    return (origin_score + destination_score) / 2


def directional_score(a: RideRequest, b: RideRequest) -> float:
    """Cosine similarity of each request's origin->destination bearing, 0..1.

    Catches the "opposite direction" false-positive named in
    docs/MATCHING_ALGORITHM.md: same corridor, same bearing -> ~1;
    same corridor, reversed bearing (180 degrees apart) -> ~0.
    """
    bearing_a = bearing_degrees(
        a.origin.lat, a.origin.lng, a.destination.lat, a.destination.lng
    )
    bearing_b = bearing_degrees(
        b.origin.lat, b.origin.lng, b.destination.lat, b.destination.lng
    )
    cosine_similarity = math.cos(math.radians(bearing_a - bearing_b))
    return (cosine_similarity + 1) / 2


def temporal_score(a: OneOffSchedule, b: OneOffSchedule) -> float:
    """Overlap of two one-off departure windows, normalized by the shorter
    window's duration, 0..1. Zero for disjoint windows.

    `OneOffSchedule`'s own validator allows `latest_departure ==
    earliest_departure` -- a precise single-instant "window," not a range
    (e.g. a rider who types the same value into both fields instead of
    giving themselves any flexibility). That's a real, reachable input, not
    just a theoretical one: nothing in the intake form or schema stops it.
    Before this fix, `overlap_seconds <= 0` treated that degenerate case
    exactly like "no overlap at all" even when the instant fell squarely
    inside the other window -- confirmed live: a precise 2pm request and a
    1:45-2:15pm request for the identical trip scored 0.0 overlap, same as
    two requests 13 hours apart, and could never match each other no matter
    how perfect every other dimension was. The fix: only a strictly
    negative `overlap_seconds` means the windows are genuinely disjoint; an
    exact zero with at least one zero-width window means that window's one
    and only acceptable instant is covered by the overlap, which is the
    best possible temporal fit for it, not the worst -- the natural limit
    of this same formula as a window's own width shrinks toward zero while
    staying fully contained in the other's range. A zero-width overlap
    between two windows that both have real width (e.g. two windows that
    merely touch at a shared boundary instant) is left scoring 0, same as
    before -- that's a different, narrower case this fix doesn't touch.
    """
    overlap_start = max(a.earliest_departure, b.earliest_departure)
    overlap_end = min(a.latest_departure, b.latest_departure)
    overlap_seconds = (overlap_end - overlap_start).total_seconds()
    if overlap_seconds < 0:
        return 0.0
    duration_a = (a.latest_departure - a.earliest_departure).total_seconds()
    duration_b = (b.latest_departure - b.earliest_departure).total_seconds()
    shortest_window = min(duration_a, duration_b)
    if shortest_window <= 0:
        return 1.0
    return min(1.0, overlap_seconds / shortest_window)


def capacity_fits(a: RideRequest, b: RideRequest, vehicle_capacity: int) -> bool:
    """Hard constraint (docs/MATCHING_ALGORITHM.md): checked separately,
    never folded into the weighted compatibility_score sum."""
    return a.seats_needed + b.seats_needed <= vehicle_capacity


# The smallest party any other request could ever contribute -- app/schemas.py's
# seats_needed has Field(ge=1), so 1 is the smallest valid partner that could
# ever exist. Used by can_ever_be_matched() below to decide whether a request
# is ruled out by capacity alone, against every possible partner, not just
# the ones actually bucketed near it right now.
MIN_PARTNER_SEATS = 1


def can_ever_be_matched(request: RideRequest, vehicle_capacity: int) -> bool:
    """Whether some partner, of any size down to MIN_PARTNER_SEATS, could
    ever satisfy capacity_fits() with `request` -- i.e. whether pooling it
    to wait for one is ever worth doing at all.

    A request whose own seats_needed already leaves no room for even the
    smallest possible partner (e.g. a party that already fills the whole
    vehicle, docs/MATCHING_ALGORITHM.md's "pairs only" engine has no third
    seat to offer it) isn't a bug by itself -- SCOPE.md's "a friend posting
    on behalf of a couple of others" is a perfectly real trip that just
    happens to have no room left for a stranger. But nothing about that
    makes it match *later*, either: capacity_fits() depends only on the
    two seat counts, never on location/time, so if it fails against the
    smallest theoretically possible partner today, no future arrival
    (closer, more compatible, whenever it shows up) changes that.
    """
    return request.seats_needed + MIN_PARTNER_SEATS <= vehicle_capacity


def explain_match(
    a: RideRequest, b: RideRequest, window_a: OneOffSchedule, window_b: OneOffSchedule
) -> str:
    """Per-pair, data-driven explanation for SCOPE.md's MVP item 6
    ("for any match, the engine can state why -- shared corridor, time
    overlap, capacity fit") -- built from the same numbers
    compatibility_score() already weighs, so every match gets its own
    explanation instead of one canned string identical for every match."""
    origin_distance = haversine_miles(
        a.origin.lat, a.origin.lng, b.origin.lat, b.origin.lng
    )
    destination_distance = haversine_miles(
        a.destination.lat, a.destination.lng, b.destination.lat, b.destination.lng
    )
    bearing_a = bearing_degrees(
        a.origin.lat, a.origin.lng, a.destination.lat, a.destination.lng
    )
    bearing_b = bearing_degrees(
        b.origin.lat, b.origin.lng, b.destination.lat, b.destination.lng
    )
    bearing_difference = abs((bearing_a - bearing_b + 180) % 360 - 180)
    overlap_start = max(window_a.earliest_departure, window_b.earliest_departure)
    overlap_end = min(window_a.latest_departure, window_b.latest_departure)
    overlap_minutes = max(0.0, (overlap_end - overlap_start).total_seconds() / 60)
    return (
        f"origins {origin_distance:.1f}mi apart, destinations {destination_distance:.1f}mi apart, "
        f"{bearing_difference:.0f}° bearing difference, {overlap_minutes:.0f}min window overlap, "
        f"capacity fits"
    )


def is_expired(request: RideRequest, now: Optional[datetime] = None) -> bool:
    """Whether `request`'s departure window has fully passed (SCOPE.md's
    "live status: open / matched / expired" -- TASKS.md #14).

    Only a OneOffSchedule has a single point in time it can be judged
    against (its own latest_departure); a RecurringSchedule is a standing
    weekly pattern with no stated end date in SCOPE.md, so it never
    expires here -- treating "today's occurrence already happened" as
    request-level expiry would be wrong, since tomorrow's occurrence
    hasn't. Whether/how a recurring request should ever expire is an open
    product question, not something to guess at (see TASKS.md #14's note).
    """
    if not isinstance(request.schedule, OneOffSchedule):
        return False
    now = now or datetime.utcnow()
    return now > request.schedule.latest_departure


def compatibility_score(
    a: RideRequest,
    b: RideRequest,
    window_a: OneOffSchedule,
    window_b: OneOffSchedule,
) -> float:
    """Weighted sum of the scored dimensions for one pair of one-off windows."""
    return (
        WEIGHT_SPATIAL * spatial_score(a, b)
        + WEIGHT_DIRECTIONAL * directional_score(a, b)
        + WEIGHT_TEMPORAL * temporal_score(window_a, window_b)
    )


def expand_schedule(
    schedule: Union[OneOffSchedule, RecurringSchedule],
    reference_date: Optional[date] = None,
    now: Optional[datetime] = None,
) -> list[OneOffSchedule]:
    """Concrete one-off windows, one per weekday in schedule.weekdays, each
    anchored to that weekday's *next* occurrence on or after reference_date
    (today, by default) -- e.g. weekdays=[0, 1, 2, 3, 4] becomes 5
    instances.

    When reference_date is left at its default (the live "today" path --
    recurring-vs-recurring scoring in on_new_request()/match_batch(), via
    _instances_for_pair() in engine.py), a weekday matching today's own
    weekday used to always land on today's calendar date, even once
    today's own latest_departure_time had already passed -- there's no
    equivalent here of is_expired()'s check for a OneOffSchedule. Confirmed
    real with a live script: two RecurringSchedule riders, both
    weekdays=[today's weekday], window 00:00-00:01 (minutes after midnight,
    so already hours past by any normal time of day) still matched for
    "today," even though today's own instance of that window is long gone.
    Harmless when both sides of a RecurringSchedule-vs-RecurringSchedule
    comparison expand with this same default reference_date (both shift the
    same way, so the overlap check still agrees with itself), but still a
    real violation of what is_expired()'s own logic exists to prevent, so
    fixed at the source rather than left for a future caller that isn't
    symmetric to trip over. Only applies when reference_date wasn't passed
    explicitly -- _instances_for_pair()'s own recurring-vs-one-off anchor
    (always a specific date the one-off rider actually asked for, never
    "today") is untouched; that side's one-off counterpart already can't be
    expired itself (is_expired() is checked upstream before scoring).

    A OneOffSchedule expands to itself (single-element list) -- already a
    one-off window, nothing to do.

    This used to anchor every weekday to the Monday-Sunday week
    *containing* reference_date, not its next occurrence -- which silently
    produced a date in the past for any weekday earlier in the week than
    reference_date itself (e.g. weekdays=[0] (Monday), expanded on a
    Thursday, used to land on the Monday 3 days *before* reference_date,
    not the upcoming one). That's invisible when comparing two
    RecurringSchedules against each other (both expand with the same
    default reference_date, so both land on the same, equally-wrong date
    for a shared weekday -- the overlap check still agrees with itself).
    But a RecurringSchedule scored against a OneOffSchedule compares actual
    calendar dates, not just times-of-day, and a one-off rider's date is
    whatever real future date they actually typed -- unrelated to
    "reference_date's own week." Confirmed real, not theoretical, with a
    live script before this fix: a recurring rider posting "every Monday,
    9:00-9:30" from a real Thursday, and a one-off rider posting the very
    next Monday, 9:05-9:20, same origin/destination -- a textbook
    same-day, overlapping-window match on every other dimension --
    expanded to a Monday 3 days in the past for the recurring side and the
    real upcoming Monday for the one-off side, so temporal_score() saw two
    windows on different calendar dates and scored 0.0 overlap; both sat
    in on_new_request()'s pool unmatched. Fix: walk forward from
    reference_date to the next date whose weekday matches, per weekday,
    instead of locating each weekday inside reference_date's own
    Monday-Sunday week -- still anchors every weekday to the same
    reference_date for any pair of schedules expanded in the same scoring
    pass (so RecurringSchedule-vs-RecurringSchedule stays exactly as
    comparable as before), but now also lines up correctly against a
    OneOffSchedule's own real calendar date, and never produces a date
    earlier than reference_date itself.

    reference_date + timedelta(days=days_ahead) can itself overflow:
    nothing in OneOffSchedule's own validator (app/schemas.py) bounds how
    far in the future earliest_departure/latest_departure can be, so
    _instances_for_pair()'s anchored path (engine.py) can hand this a
    reference_date within ~6 days of date.max -- same documented gap
    app/privacy.py's _shift_datetime() already clamps for on the fuzzing
    side (task 50). Confirmed real with a live engine/store call before
    this fix: a pooled RecurringSchedule rider plus an incoming
    OneOffSchedule rider dated 9999-12-29 (passes OneOffSchedule's own
    checks -- it only validates ordering, not range) raised a bare
    `OverflowError: date value out of range` straight out of
    on_new_request(), dropping that request mid-scoring before it ever
    reached self._unmatched -- the poster still gets a normal 201, but the
    row sits status=open forever and can never match anyone. Same
    "clamp instead of crash" fix as _shift_datetime(): catch the
    OverflowError and clamp to date.max.
    """
    if isinstance(schedule, OneOffSchedule):
        return [schedule]

    live_today = reference_date is None
    reference_date = reference_date or date.today()
    now = now or datetime.utcnow()
    instances = []
    for weekday in schedule.weekdays:
        days_ahead = (weekday - reference_date.weekday()) % 7
        if (
            live_today
            and days_ahead == 0
            and now > datetime.combine(reference_date, schedule.latest_departure_time)
        ):
            days_ahead = 7
        try:
            instance_date = reference_date + timedelta(days=days_ahead)
        except OverflowError:
            instance_date = date.max
        instances.append(
            OneOffSchedule(
                earliest_departure=datetime.combine(
                    instance_date, schedule.earliest_departure_time
                ),
                latest_departure=datetime.combine(
                    instance_date, schedule.latest_departure_time
                ),
            )
        )
    return instances
