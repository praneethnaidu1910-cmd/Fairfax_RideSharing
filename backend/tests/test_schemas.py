from datetime import datetime, time, timedelta

import pytest
from pydantic import ValidationError

from app.sample_data import SAMPLE_REQUESTS
from app.schemas import (
    MAX_TEXT_FIELD_LENGTH,
    Location,
    OneOffSchedule,
    RecurringSchedule,
    RequestStatus,
    RideRequest,
    RideRequestCreate,
)


def _one_off_schedule() -> OneOffSchedule:
    return OneOffSchedule(
        earliest_departure=datetime.utcnow(),
        latest_departure=datetime.utcnow() + timedelta(minutes=30),
    )


def test_ride_request_with_one_off_schedule_validates():
    req = RideRequest(
        rider_id="rider-1",
        origin=Location(lat=38.8462, lng=-77.3064),  # Fairfax, VA
        destination=Location(lat=38.9586, lng=-77.3570),  # Reston, VA
        schedule=_one_off_schedule(),
        seats_needed=2,
        contact="555-0100",
    )
    assert req.seats_needed == 2
    assert req.id is not None
    assert isinstance(req.schedule, OneOffSchedule)
    assert req.status == RequestStatus.OPEN


def test_ride_request_with_recurring_schedule_validates():
    req = RideRequest(
        rider_id="rider-2",
        origin=Location(lat=38.8965, lng=-77.4318),  # Chantilly, VA
        destination=Location(lat=38.9586, lng=-77.3570),  # Reston, VA
        schedule=RecurringSchedule(
            weekdays=[0, 1, 2, 3, 4],
            earliest_departure_time=time(9, 0),
            latest_departure_time=time(9, 30),
        ),
        contact="555-0101",
    )
    assert isinstance(req.schedule, RecurringSchedule)
    assert req.schedule.weekdays == [0, 1, 2, 3, 4]


def test_one_off_schedule_rejects_inverted_window():
    with pytest.raises(ValidationError):
        OneOffSchedule(
            earliest_departure=datetime.utcnow(),
            latest_departure=datetime.utcnow() - timedelta(minutes=1),
        )


def test_one_off_schedule_rejects_timezone_aware_datetimes():
    # Pydantic parses an ISO 8601 string with an offset ("-05:00") or a "Z"
    # suffix into a tz-aware datetime, but every other datetime in this
    # codebase (datetime.utcnow() in scoring.is_expired(), the
    # DateTime(timezone=False) columns app/models.py persists to) is
    # naive. Confirmed real, not theoretical, before this fix: POST
    # /requests with a tz-aware earliest_departure 500'd with a bare
    # TypeError ("can't compare offset-naive and offset-aware datetimes")
    # the moment _check_window compared it against the also-tz-aware
    # latest_departure, and an already-posted one with only one field
    # tz-aware 500'd the same way the first time is_expired() ran. This
    # should 422 here instead, at the one place client input enters this
    # shape, the same way Location already rejects an out-of-range
    # lat/lng rather than letting bad input reach the matching engine.
    with pytest.raises(ValidationError):
        OneOffSchedule(
            earliest_departure="2026-01-01T14:00:00-05:00",
            latest_departure="2026-01-01T14:30:00-05:00",
        )
    with pytest.raises(ValidationError):
        OneOffSchedule(
            earliest_departure="2026-01-01T14:00:00Z",
            latest_departure="2026-01-01T14:30:00",
        )


def test_recurring_schedule_rejects_timezone_aware_times():
    # Same gap as OneOffSchedule above, on a bare `time` instead of a
    # `datetime` -- "09:00:00-05:00" parses to a tz-aware time, and
    # comparing it against the naive latest_departure_time below used to
    # 500 with the same kind of uncaught TypeError rather than a clean
    # validation error.
    with pytest.raises(ValidationError):
        RecurringSchedule(
            weekdays=[0, 1],
            earliest_departure_time="09:00:00-05:00",
            latest_departure_time=time(9, 30),
        )


def test_recurring_schedule_rejects_invalid_weekday():
    with pytest.raises(ValidationError):
        RecurringSchedule(
            weekdays=[7],
            earliest_departure_time=time(9, 0),
            latest_departure_time=time(9, 30),
        )


def test_recurring_schedule_rejects_empty_weekdays():
    with pytest.raises(ValidationError):
        RecurringSchedule(
            weekdays=[],
            earliest_departure_time=time(9, 0),
            latest_departure_time=time(9, 30),
        )


def test_recurring_schedule_rejects_duplicate_weekdays():
    # `weekdays` means "which days of the week" -- a set of at most 7
    # distinct values (0-6) -- but nothing stopped a value from repeating
    # before this fix, even though every individual value was still in
    # range. app/matching/scoring.py's expand_schedule() materializes one
    # OneOffSchedule per entry in this list, duplicates included, and both
    # match_batch() and on_new_request() score every one of those windows
    # against every candidate window -- so a long enough run of duplicates
    # (confirmed live: weekdays=[0]*20000 took on_new_request() from
    # sub-millisecond to ~180ms scoring a single ordinary request next to
    # it) is a real, single-POST resource-exhaustion vector, not just a
    # wasted payload, since a RecurringSchedule like this never expires and
    # stays in the live matching pool for as long as the process runs.
    with pytest.raises(ValidationError):
        RecurringSchedule(
            weekdays=[0, 0],
            earliest_departure_time=time(9, 0),
            latest_departure_time=time(9, 30),
        )


def test_ride_request_create_rejects_a_schedule_mixing_one_off_and_recurring_fields():
    # `schedule` is `Union[OneOffSchedule, RecurringSchedule]` with no
    # discriminator -- before extra="forbid", a dict carrying fields from
    # both shapes at once silently matched RecurringSchedule (the second
    # Union member) and dropped earliest_departure/latest_departure
    # entirely, no error, even though the input never said "this is a
    # recurring request" on its own terms.
    with pytest.raises(ValidationError):
        RideRequestCreate(
            rider_id="rider-1",
            origin=Location(lat=38.8462, lng=-77.3064),
            destination=Location(lat=38.9757, lng=-77.6122),
            schedule={
                "earliest_departure": "2026-12-01T09:00:00",
                "latest_departure": "2026-12-01T09:30:00",
                "weekdays": [0, 1, 2],
                "earliest_departure_time": "09:00:00",
                "latest_departure_time": "09:30:00",
            },
            contact="555-0000",
        )


def test_one_off_schedule_rejects_stray_recurring_fields():
    with pytest.raises(ValidationError):
        OneOffSchedule(
            earliest_departure=datetime.utcnow(),
            latest_departure=datetime.utcnow() + timedelta(minutes=30),
            weekdays=[0, 1],
        )


def test_recurring_schedule_rejects_stray_one_off_fields():
    with pytest.raises(ValidationError):
        RecurringSchedule(
            weekdays=[0, 1],
            earliest_departure_time=time(9, 0),
            latest_departure_time=time(9, 30),
            earliest_departure=datetime.utcnow(),
        )


def test_contact_present_on_model_but_not_required_serialized_elsewhere():
    # Flags the field per TASKS.md #1; excluding it from pre-match API
    # responses is task 6's response-shaping work, not tested here.
    req = RideRequest(
        rider_id="rider-3",
        origin=Location(lat=38.8462, lng=-77.3064),
        destination=Location(lat=38.9586, lng=-77.3570),
        schedule=_one_off_schedule(),
        contact="555-0102",
    )
    assert req.contact == "555-0102"
    assert "contact" in req.model_dump()


@pytest.mark.parametrize(
    "lat,lng",
    [
        (999.0, -77.3064),  # out-of-range latitude
        (38.8462, -500.0),  # out-of-range longitude
        (90.1, 0.0),  # just past the real-world pole boundary
        (-90.1, 0.0),
        (0.0, 180.1),
        (0.0, -180.1),
    ],
)
def test_location_rejects_out_of_range_coordinates(lat, lng):
    # Without range validation, an impossible point like lat=999 was
    # silently accepted and fed straight into app/geo.py's haversine/
    # bearing math (no error -- math.sin/cos don't care that 999 isn't a
    # real latitude), so a client typo or a bad geocoding parse would
    # quietly produce nonsense match scores instead of a clear rejection.
    with pytest.raises(ValidationError):
        Location(lat=lat, lng=lng)


def test_location_accepts_boundary_coordinates():
    # The real-world edges themselves (poles, antimeridian) are valid and
    # must not be rejected by an off-by-one bound.
    Location(lat=90.0, lng=180.0)
    Location(lat=-90.0, lng=-180.0)


def test_coarse_cell_is_stable_h3_index():
    loc = Location(lat=38.8462, lng=-77.3064)
    cell = loc.coarse_cell()
    assert isinstance(cell, str)
    assert cell == loc.coarse_cell()


def test_sample_data_loads_and_validates():
    assert len(SAMPLE_REQUESTS) > 0
    assert all(isinstance(r, RideRequest) for r in SAMPLE_REQUESTS)


def test_sample_data_has_both_schedule_kinds():
    assert any(isinstance(r.schedule, OneOffSchedule) for r in SAMPLE_REQUESTS)
    assert any(isinstance(r.schedule, RecurringSchedule) for r in SAMPLE_REQUESTS)


def test_sample_data_has_both_stranger_and_group_requests():
    assert any(r.seats_needed == 1 for r in SAMPLE_REQUESTS)
    assert any(r.seats_needed > 1 for r in SAMPLE_REQUESTS)


def _create_payload(**overrides):
    base = dict(
        rider_id="rider-x",
        origin=Location(lat=38.8462, lng=-77.3064),
        destination=Location(lat=38.9586, lng=-77.3570),
        schedule=_one_off_schedule(),
        contact="555-0199",
    )
    base.update(overrides)
    return base


@pytest.mark.parametrize("field", ["rider_id", "contact"])
def test_ride_request_create_rejects_empty_rider_id_or_contact(field):
    # Without this, an empty contact reached a real match untouched --
    # the matched counterpart's reveal would show nothing to actually
    # contact, silently defeating SCOPE.md's whole stated reason for
    # collecting this field. RideRequest itself (the stored/internal
    # shape) deliberately keeps no such constraint, since it also has to
    # represent an already-anonymized row (TASKS.md #17) whose `contact`
    # was intentionally blanked to "" -- the constraint only belongs at
    # this intake boundary.
    with pytest.raises(ValidationError):
        RideRequestCreate(**_create_payload(**{field: ""}))


@pytest.mark.parametrize("field", ["rider_id", "contact"])
@pytest.mark.parametrize("blank", [" ", "   ", "\t", "\n "])
def test_ride_request_create_rejects_whitespace_only_rider_id_or_contact(field, blank):
    # Field(min_length=1) alone isn't enough -- a whitespace-only string
    # has length >= 1, so it sailed through the fix above untouched.
    # Confirmed this was real: RideRequestCreate(rider_id="   ", ...,
    # contact="   ") validated cleanly before this test existed, and a
    # live POST /requests with the same payload returned 201 -- the exact
    # "Matched! Your ride partner, :" / blank Contact line gap the
    # non-empty fix above was supposed to close, just one whitespace
    # character away from it.
    with pytest.raises(ValidationError):
        RideRequestCreate(**_create_payload(**{field: blank}))


@pytest.mark.parametrize("field", ["rider_id", "contact"])
@pytest.mark.parametrize(
    "invisible",
    [
        "​​​",  # zero-width space, x3
        "﻿",  # BOM / zero-width no-break space
        "‌‍",  # zero-width non-joiner + joiner
        " ​ ",  # a real space on each side, invisible in between
    ],
)
def test_ride_request_create_rejects_a_rider_id_or_contact_made_only_of_invisible_characters(
    field, invisible
):
    # str.strip() only recognizes whitespace -- a Unicode "format"
    # character like a zero-width space or the BOM isn't whitespace as
    # far as Python is concerned, so none of these were caught by the
    # whitespace-only fix just above. Every one of them is specifically
    # designed to render as nothing, though, so a rider_id/contact made up
    # of only these is exactly as blank to the matched counterpart's
    # reveal as "   " already is -- just invisible instead of using
    # spaces. Confirmed this was real, not theoretical: this exact payload
    # validated cleanly and a live POST /requests with it returned a real
    # 201 before this fix.
    with pytest.raises(ValidationError):
        RideRequestCreate(**_create_payload(**{field: invisible}))


@pytest.mark.parametrize("field", ["rider_id", "contact"])
@pytest.mark.parametrize(
    "control_only",
    [
        "\x01\x02\x03",  # C0 control characters, none of them whitespace
        "\x7f",  # DEL
        "\x01 \x02",  # a real space surrounded by invisible controls
    ],
)
def test_ride_request_create_rejects_a_rider_id_or_contact_made_only_of_control_characters(
    field, control_only
):
    # The invisible-characters fix just above only ever checked Unicode
    # category Cf (zero-width space, BOM, ...) -- category Cc (the C0/C1
    # control characters) renders exactly as invisibly in a real browser,
    # but isn't Cf and (apart from \t\n\r\x0b\x0c) isn't whitespace either,
    # so none of these were caught by either existing check. Confirmed
    # this was real, not theoretical: RideRequestCreate(rider_id="\x01\x02\x03",
    # ..., contact="\x01\x02\x03") validated cleanly and a live POST
    # /requests with the same payload returned a real 201 before this fix.
    with pytest.raises(ValidationError):
        RideRequestCreate(**_create_payload(**{field: control_only}))


def test_ride_request_create_keeps_a_real_value_with_an_incidental_control_character():
    # Same reasoning as the incidental-invisible-character test above --
    # a real name that happens to carry a stray control character still
    # has real, visible content, so it's left alone rather than rejected.
    req = RideRequestCreate(**_create_payload(rider_id="J\x01ohn"))
    assert req.rider_id == "J\x01ohn"


def test_ride_request_create_keeps_incidental_surrounding_whitespace_on_a_real_value():
    # The fix rejects blank-after-stripping input, but doesn't itself
    # strip a value that has real content -- "John" typed with a stray
    # leading/trailing space is still "John", not an error.
    req = RideRequestCreate(**_create_payload(rider_id=" John "))
    assert req.rider_id == " John "


def test_ride_request_create_keeps_a_real_value_with_an_incidental_invisible_character():
    # Same reasoning as the whitespace test above, one level stricter:
    # a real name that happens to carry a stray zero-width character isn't
    # "made up of only invisible characters" -- it still has real, visible
    # content, so it's left alone rather than rejected or normalized.
    req = RideRequestCreate(**_create_payload(rider_id="J​ohn"))
    assert req.rider_id == "J​ohn"


@pytest.mark.parametrize("field", ["rider_id", "contact"])
def test_ride_request_create_rejects_a_nul_character_in_rider_id_or_contact(field):
    # A NUL byte is neither empty nor whitespace, so Field(min_length=1)
    # and _reject_blank both let it through -- but rider_id/contact end up
    # in a Postgres text column (app/store.py's _to_orm()), and libpq
    # refuses to send a string containing one. Confirmed this was real,
    # not theoretical, with a live TestClient call before this fix: POST
    # /requests with rider_id="rider-\u0000null" validated cleanly here
    # and then 500'd inside RequestStore.add()'s session.commit() with
    # `ValueError: A string literal cannot contain NUL (0x00) characters`,
    # not a 422 from intake.
    with pytest.raises(ValidationError):
        RideRequestCreate(**_create_payload(**{field: "a\x00b"}))


@pytest.mark.parametrize("field", ["rider_id", "contact"])
def test_ride_request_create_rejects_a_rider_id_or_contact_past_the_length_ceiling(
    field,
):
    # Field(min_length=1) put a floor on rider_id/contact but never a
    # ceiling -- app/models.py's backing columns are a plain SQLAlchemy
    # String (no length), so Postgres stores whatever comes in without
    # complaint. Confirmed this was real, not theoretical, with a live
    # TestClient call before this fix: POST /requests with a
    # 50,000-character rider_id and contact validated cleanly and came
    # back a real 201, and the following GET /requests response -- the
    # open list every anonymous caller polls -- was itself 5MB+.
    with pytest.raises(ValidationError):
        RideRequestCreate(
            **_create_payload(**{field: "a" * (MAX_TEXT_FIELD_LENGTH + 1)})
        )


@pytest.mark.parametrize("field", ["rider_id", "contact"])
def test_ride_request_create_keeps_a_rider_id_or_contact_exactly_at_the_length_ceiling(
    field,
):
    # The fix above must not reject a real value that merely reaches the
    # ceiling -- only one that runs past it.
    req = RideRequestCreate(**_create_payload(**{field: "a" * MAX_TEXT_FIELD_LENGTH}))
    assert len(getattr(req, field)) == MAX_TEXT_FIELD_LENGTH


def test_ride_request_create_rejects_seats_needed_beyond_postgres_integer_range():
    # Field(ge=1) put a floor on seats_needed but never a ceiling --
    # app/models.py's seats_needed column is a plain Postgres INTEGER (4
    # bytes), so a value past its signed range can't be stored at all.
    # Confirmed this was real, not theoretical, with a live TestClient
    # call before this fix: POST /requests with
    # seats_needed=99999999999999 validated cleanly here and then raised
    # a bare `psycopg2.errors.NumericValueOutOfRange: integer out of
    # range` inside RequestStore.add()'s session.commit(), a real 500,
    # not a 422 from intake.
    with pytest.raises(ValidationError):
        RideRequestCreate(**_create_payload(seats_needed=99_999_999_999_999))


def test_ride_request_itself_also_rejects_seats_needed_beyond_postgres_integer_range():
    # Same bound on the internal/stored shape, not just the intake
    # boundary -- unlike rider_id/contact (NonBlankStr), there's no
    # legitimate already-stored row this would ever need to still load:
    # nothing in this codebase ever raises a request's own seats_needed
    # after intake, so a stored row can never legitimately carry a value
    # this fix wouldn't already have rejected on the way in.
    with pytest.raises(ValidationError):
        RideRequest(
            rider_id="rider-x",
            origin=Location(lat=38.8462, lng=-77.3064),
            destination=Location(lat=38.9586, lng=-77.3570),
            schedule=_one_off_schedule(),
            seats_needed=99_999_999_999_999,
            contact="555-0199",
        )


def test_ride_request_itself_still_accepts_an_anonymized_blank_contact():
    # app/store.py's _from_orm() reconstructs a RideRequest straight from
    # a stored row, including an already-anonymized one -- this must keep
    # working after the intake-side fix above.
    req = RideRequest(
        rider_id="rider-anonymized",
        origin=Location(lat=38.8462, lng=-77.3064),
        destination=Location(lat=38.9586, lng=-77.3570),
        schedule=_one_off_schedule(),
        contact="",
    )
    assert req.contact == ""
