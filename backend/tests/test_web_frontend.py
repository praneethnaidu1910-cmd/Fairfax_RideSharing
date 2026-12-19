"""TASKS.md #11: minimal frontend, verified against the page routes
themselves (not just the JSON API underneath them)."""

import re
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from app.main import app

FAIRFAX = (38.8462, -77.3064)
ALDIE = (38.9757, -77.6122)


def _one_off_form(rider_id, contact="555-0100-secret"):
    earliest = datetime.utcnow() + timedelta(hours=2)
    latest = earliest + timedelta(minutes=30)
    return {
        "rider_id": rider_id,
        "origin_place": "Fairfax",
        "origin_lat": str(FAIRFAX[0]),
        "origin_lng": str(FAIRFAX[1]),
        "destination_place": "Aldie",
        "destination_lat": str(ALDIE[0]),
        "destination_lng": str(ALDIE[1]),
        "schedule_type": "one_off",
        "earliest_departure": earliest.isoformat(timespec="minutes"),
        "latest_departure": latest.isoformat(timespec="minutes"),
        "seats_needed": "1",
        "contact": contact,
    }


def test_new_page_renders_a_form():
    with TestClient(app) as client:
        response = client.get("/new")

    assert response.status_code == 200
    assert "<form" in response.text
    assert 'name="origin_place"' in response.text


def test_browse_page_lists_no_requests_initially():
    with TestClient(app) as client:
        response = client.get("/browse")

    assert response.status_code == 200
    assert "No open requests yet" in response.text


def test_submitting_form_creates_request_visible_on_browse_page():
    form_data = _one_off_form("web-form-rider")

    with TestClient(app) as client:
        post_response = client.post("/new", data=form_data, follow_redirects=False)
        assert post_response.status_code == 303
        # Redirects to the rider's own "waiting for a match" page (#12),
        # not straight to /browse -- that page is where request_id lives.
        location = post_response.headers["location"]
        assert location.startswith("/mine/")

        mine_response = client.get(location)
        browse_response = client.get("/browse")

    assert mine_response.status_code == 200
    assert "Waiting for a match" in mine_response.text
    assert browse_response.status_code == 200
    assert "web-form-rider" in browse_response.text
    # Privacy: neither page is anything but the coarse/no-contact view --
    # never the precise coordinates or contact submitted above.
    for page in (mine_response.text, browse_response.text):
        assert "555-0100-secret" not in page
        assert str(FAIRFAX[0]) not in page
        assert str(FAIRFAX[1]) not in page


def test_submitting_recurring_schedule_creates_request_visible_on_browse_page():
    form_data = {
        "rider_id": "recurring-rider",
        "origin_place": "Fairfax",
        "origin_lat": str(FAIRFAX[0]),
        "origin_lng": str(FAIRFAX[1]),
        "destination_place": "Aldie",
        "destination_lat": str(ALDIE[0]),
        "destination_lng": str(ALDIE[1]),
        "schedule_type": "recurring",
        "weekdays": ["0", "2", "4"],
        "earliest_departure_time": "09:00",
        "latest_departure_time": "09:30",
        "seats_needed": "1",
        "contact": "555-0200",
    }

    with TestClient(app) as client:
        post_response = client.post("/new", data=form_data, follow_redirects=False)
        assert post_response.status_code == 303

        browse_response = client.get("/browse")

    assert browse_response.status_code == 200
    assert "recurring-rider" in browse_response.text


def test_browse_page_shows_recurring_weekdays_as_day_names_not_raw_integers():
    # Not a numbered "Up next" item -- found while reading app/templates/
    # for a real bug. /new's own form (new_request.html) already maps
    # weekdays=[0..6] to "Mon".."Sun" for its checkboxes, but /browse
    # (browse.html) -- the page SCOPE.md's whole "privacy-safe browsing"
    # MVP item is about, the one a real stranger reads to decide whether a
    # recurring commuter's days line up with their own -- rendered the raw
    # Python list straight through instead: "Recurring: days [0, 2, 4],
    # ...". That's genuinely misleading, not just unpolished: 0-indexed,
    # Monday-first weekday numbering isn't a convention most people know on
    # sight (plenty would guess 0 means Sunday), so a real reader has no
    # way to tell which days this request actually covers without reading
    # this app's own source. Confirmed real, not theoretical, with a live
    # TestClient call before this fix: posting weekdays=["0","2","4"] and
    # then reading /browse's own response text showed the literal
    # substring "[0, 2, 4]", not "Mon, Wed, Fri".
    form_data = {
        "rider_id": "weekday-names-rider",
        "origin_place": "Fairfax",
        "origin_lat": str(FAIRFAX[0]),
        "origin_lng": str(FAIRFAX[1]),
        "destination_place": "Aldie",
        "destination_lat": str(ALDIE[0]),
        "destination_lng": str(ALDIE[1]),
        "schedule_type": "recurring",
        "weekdays": ["0", "2", "4"],
        "earliest_departure_time": "09:00",
        "latest_departure_time": "09:30",
        "seats_needed": "1",
        "contact": "555-0201",
    }

    with TestClient(app) as client:
        post_response = client.post("/new", data=form_data, follow_redirects=False)
        assert post_response.status_code == 303

        browse_response = client.get("/browse")

    assert browse_response.status_code == 200
    assert "Mon, Wed, Fri" in browse_response.text
    assert "[0, 2, 4]" not in browse_response.text


def test_missing_geocoded_coordinates_reprompts_form_without_creating_request():
    form_data = _one_off_form("no-geocode-rider")
    form_data["origin_lat"] = ""
    form_data["origin_lng"] = ""

    with TestClient(app) as client:
        response = client.post("/new", data=form_data, follow_redirects=False)
        assert response.status_code == 400
        assert "Could not resolve pickup place" in response.text

        browse_response = client.get("/browse")

    assert "no-geocode-rider" not in browse_response.text


def test_non_numeric_seats_needed_reprompts_form_instead_of_a_raw_422():
    # seats_needed used to be typed `int = Form(1)` directly on the route --
    # FastAPI/pydantic coerced it to int *before* submit_new_request() (and
    # its own try/except) ever ran, so a non-numeric value never reached
    # this endpoint's own error handling. Confirmed real, not theoretical,
    # before this fix: this exact payload returned a bare
    # `{"detail":[{"type":"int_parsing",...}]}` JSON body, not the form
    # page every other bad field on this form re-renders with its own
    # "Couldn't post that request: ..." message.
    form_data = _one_off_form("seats-garbage-rider")
    form_data["seats_needed"] = "abc"

    with TestClient(app) as client:
        response = client.post("/new", data=form_data, follow_redirects=False)
        browse_response = client.get("/browse")

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("text/html")
    assert "Couldn" in response.text and "post that request" in response.text
    assert "seats-garbage-rider" not in browse_response.text


def test_blank_seats_needed_still_defaults_to_one():
    # Same fix as above, but for the "cleared the number field entirely"
    # case rather than a non-numeric one -- this one should keep working
    # exactly like it did when seats_needed was `int = Form(1)`, not start
    # rejecting a blank field as a mistake.
    form_data = _one_off_form("seats-blank-rider")
    form_data["seats_needed"] = ""

    with TestClient(app) as client:
        response = client.post("/new", data=form_data, follow_redirects=False)
        assert response.status_code == 303

        browse_response = client.get("/browse")

    assert "seats-blank-rider" in browse_response.text
    assert "1 seat(s)" in browse_response.text


def test_non_numeric_weekday_reprompts_form_instead_of_a_raw_422():
    # Same underlying bug as seats_needed above, just on `weekdays` (it was
    # `list[int] = Form([])`) -- confirmed real the same way: weekdays=
    # ["abc"] 422'd with FastAPI's raw JSON body instead of this form's own
    # error page before this fix.
    form_data = {
        "rider_id": "weekday-garbage-rider",
        "origin_place": "Fairfax",
        "origin_lat": str(FAIRFAX[0]),
        "origin_lng": str(FAIRFAX[1]),
        "destination_place": "Aldie",
        "destination_lat": str(ALDIE[0]),
        "destination_lng": str(ALDIE[1]),
        "schedule_type": "recurring",
        "weekdays": ["abc"],
        "earliest_departure_time": "09:00",
        "latest_departure_time": "09:30",
        "seats_needed": "1",
        "contact": "555-0300",
    }

    with TestClient(app) as client:
        response = client.post("/new", data=form_data, follow_redirects=False)
        browse_response = client.get("/browse")

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("text/html")
    assert "Couldn" in response.text and "post that request" in response.text
    assert "weekday-garbage-rider" not in browse_response.text


def test_recurring_form_recheck_shows_the_right_weekday_boxes_after_an_unrelated_error():
    # weekdays is now taken in as list[str] (see the fix above) -- this
    # proves the checkbox re-check in new_request.html (`day|string in
    # form.weekdays`) still lines up correctly with that string-typed form
    # state, for a failure that has nothing to do with weekdays at all
    # (a bad geocode here), not just that a well-formed recurring
    # submission still succeeds.
    form_data = {
        "rider_id": "recurring-recheck-rider",
        "origin_place": "Nowhereville",
        "origin_lat": "",
        "origin_lng": "",
        "destination_place": "Aldie",
        "destination_lat": str(ALDIE[0]),
        "destination_lng": str(ALDIE[1]),
        "schedule_type": "recurring",
        "weekdays": ["1", "3"],
        "earliest_departure_time": "09:00",
        "latest_departure_time": "09:30",
        "seats_needed": "1",
        "contact": "555-0400",
    }

    with TestClient(app) as client:
        response = client.post("/new", data=form_data, follow_redirects=False)

    assert response.status_code == 400
    checked_values = re.findall(r'value="(\d)"\s*checked', response.text)
    assert checked_values == ["1", "3"]


def test_unrecognized_schedule_type_still_rechecks_the_one_off_radio_on_an_unrelated_error():
    # web.py's own rule (see submit_new_request()'s docstring comment on
    # schedule_type) is "anything that isn't literally 'recurring' is
    # one-off" -- that's the branch a request with schedule_type="banana"
    # (or "", from a non-browser client that omits the field while also
    # failing some other check) actually gets posted as. The template's
    # checked-logic didn't agree: `{% if not form or form.schedule_type ==
    # 'one_off' %}` only re-checked the one-off radio for the exact literal
    # 'one_off', so any other value left *both* radios unchecked on a
    # re-render -- a form that visually shows no schedule type selected,
    # even though the backend would in fact treat it as one-off. Confirmed
    # real before this fix: posting schedule_type="banana" alongside an
    # unresolved origin (to force the 400 re-render) left zero `checked`
    # attributes anywhere in the response.
    form_data = _one_off_form("schedule-type-radio-rider")
    form_data["schedule_type"] = "banana"
    form_data["origin_lat"] = ""
    form_data["origin_lng"] = ""

    with TestClient(app) as client:
        response = client.post("/new", data=form_data, follow_redirects=False)

    assert response.status_code == 400
    assert response.text.count("checked") == 1
    one_off_input = response.text[
        response.text.find('value="one_off"') : response.text.find('value="recurring"')
    ]
    assert "checked" in one_off_input


def test_missing_rider_id_field_entirely_reprompts_form_instead_of_a_raw_422():
    # rider_id/origin_place/destination_place/schedule_type/contact used to
    # be typed `str = Form(...)` -- a *required* Form field -- which meant
    # FastAPI 422'd with its own raw JSON body before submit_new_request()
    # (and its own try/except below) ever ran, the same inconsistent-error-
    # path shape as seats_needed/weekdays' own fix above, just for a field
    # left out of the request entirely instead of present-but-malformed.
    # Confirmed real, not theoretical, before this fix: leaving rider_id out
    # of the form body altogether returned a bare
    # `{"detail":[{"type":"missing",...}]}` JSON body, not this form's own
    # "Couldn't post that request: ..." page.
    form_data = _one_off_form("unused-rider-id")
    del form_data["rider_id"]

    with TestClient(app) as client:
        response = client.post("/new", data=form_data, follow_redirects=False)
        browse_response = client.get("/browse")

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("text/html")
    assert "Couldn" in response.text and "post that request" in response.text
    assert "unused-rider-id" not in browse_response.text


def test_missing_contact_field_entirely_reprompts_form_instead_of_a_raw_422():
    # Same fix as rider_id above, on `contact` instead.
    form_data = _one_off_form("contact-missing-rider")
    del form_data["contact"]

    with TestClient(app) as client:
        response = client.post("/new", data=form_data, follow_redirects=False)
        browse_response = client.get("/browse")

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("text/html")
    assert "Couldn" in response.text and "post that request" in response.text
    assert "contact-missing-rider" not in browse_response.text


def test_missing_origin_place_field_entirely_reprompts_form_instead_of_a_raw_422():
    # Same fix as rider_id above, on `origin_place` instead -- a missing
    # place name also leaves origin_lat/origin_lng unset for any real
    # client (they're only ever filled in by app.js's own geocode lookup
    # against this exact field), so this lands on the existing "could not
    # resolve" check rather than crashing on the missing field itself.
    form_data = _one_off_form("origin-place-missing-rider")
    del form_data["origin_place"]
    form_data["origin_lat"] = ""
    form_data["origin_lng"] = ""

    with TestClient(app) as client:
        response = client.post("/new", data=form_data, follow_redirects=False)
        browse_response = client.get("/browse")

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("text/html")
    assert "Could not resolve pickup place" in response.text
    assert "origin-place-missing-rider" not in browse_response.text


def test_missing_destination_place_field_entirely_reprompts_form_instead_of_a_raw_422():
    # Same fix as rider_id above, on `destination_place` instead.
    form_data = _one_off_form("destination-place-missing-rider")
    del form_data["destination_place"]
    form_data["destination_lat"] = ""
    form_data["destination_lng"] = ""

    with TestClient(app) as client:
        response = client.post("/new", data=form_data, follow_redirects=False)
        browse_response = client.get("/browse")

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("text/html")
    assert "Could not resolve destination place" in response.text
    assert "destination-place-missing-rider" not in browse_response.text


def test_missing_latest_departure_field_entirely_does_not_render_the_literal_word_none():
    # The eight `Optional[str] = Form(None)` fields (origin_lat/origin_lng/
    # destination_lat/destination_lng/earliest_departure/latest_departure/
    # earliest_departure_time/latest_departure_time) come through as a real
    # Python `None`, not `""`, when a client omits them entirely. Before
    # this fix, `form_values` carried that `None` straight into the
    # template, whose `{{ form.x if form else '' }}` only guards `form`
    # itself being `None` -- so Jinja printed Python's own `str(None)`,
    # writing the literal text "None" into this *visible* datetime-local
    # field's `value=` attribute on the re-rendered form. Confirmed real,
    # not theoretical, before this fix: leaving `latest_departure` out of
    # the form body left `value="None"` sitting in the response.
    form_data = _one_off_form("latest-departure-missing-rider")
    del form_data["latest_departure"]

    with TestClient(app) as client:
        response = client.post("/new", data=form_data, follow_redirects=False)

    assert response.status_code == 400
    assert 'value="None"' not in response.text
    assert (
        'id="latest_departure" name="latest_departure"\n           value=""'
        in response.text
    )


def test_missing_origin_lat_field_entirely_does_not_poison_a_resubmission_with_the_literal_word_none():
    # Same gap as the test above, but on a *hidden* field (origin_lat), and
    # compounding into a second, worse bug on resubmission: before this
    # fix, the poisoned "None" string carried into the hidden origin_lat
    # field's value= attribute was itself truthy, so a rider who just hit
    # "Post request" again (the obvious thing to do after any form error)
    # sailed past `if not origin_lat` and crashed on `float("None")` --
    # replacing the original, actionable "Could not resolve pickup place"
    # message with a confusing Python-internals one on the very next,
    # otherwise-identical submission.
    form_data = _one_off_form("origin-lat-missing-rider")
    del form_data["origin_lat"]
    del form_data["origin_lng"]

    with TestClient(app) as client:
        first_response = client.post("/new", data=form_data, follow_redirects=False)
        assert first_response.status_code == 400
        assert "Could not resolve pickup place" in first_response.text
        assert 'value="None"' not in first_response.text

        second_response = client.post("/new", data=form_data, follow_redirects=False)

    assert second_response.status_code == 400
    assert "Could not resolve pickup place" in second_response.text
    assert "could not convert string to float" not in second_response.text


def test_missing_schedule_type_field_entirely_still_posts_as_one_off():
    # Same fix as rider_id above, on `schedule_type` instead -- but unlike
    # the other four fields, a missing schedule_type isn't itself a reason
    # to reject the request: this endpoint already treats any value that
    # isn't literally "recurring" as one-off, so a missing one falls
    # through to that exact same existing branch rather than needing its
    # own new error case.
    form_data = _one_off_form("schedule-type-missing-rider")
    del form_data["schedule_type"]

    with TestClient(app) as client:
        response = client.post("/new", data=form_data, follow_redirects=False)
        assert response.status_code == 303

        browse_response = client.get("/browse")

    assert "schedule-type-missing-rider" in browse_response.text
