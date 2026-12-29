"""Phase 7 (docs/BUILD_PLAN.md): "cache geocode results in Postgres."

Exercises app/geocode_cache.py's GeocodeCacheStore directly (a miss, a
save, then a hit; normalization so "GMU"/" gmu "/"Gmu" share one row;
restart-survival, same shape as test_store_persistence.py's own
RequestStore acceptance test) and app/geocoding.py's geocode_place()
integration (a cache hit skips the real Nominatim call and the rate
limiter entirely; a cache miss falls through to Nominatim and then
writes the result back).
"""

import os
from unittest.mock import MagicMock, patch

from sqlalchemy import create_engine, text

from app.db import make_session_factory
from app.geocode_cache import GeocodeCacheStore, normalize_place_name
from app.geocoding import geocode_place
from app.schemas import Location


def _fresh_store() -> GeocodeCacheStore:
    return GeocodeCacheStore(make_session_factory(os.environ["DATABASE_URL"]))


def test_normalize_place_name_collapses_case_and_whitespace():
    assert normalize_place_name("GMU") == normalize_place_name(" gmu ")
    assert normalize_place_name("GMU") == normalize_place_name("Gmu")
    assert normalize_place_name("Fairfax  Corner") == normalize_place_name(
        "fairfax corner"
    )


def test_get_returns_none_on_a_miss():
    store = _fresh_store()
    assert store.get("George Mason University") is None


def test_save_then_get_returns_the_saved_location():
    store = _fresh_store()
    location = Location(lat=38.8462, lng=-77.3064)

    store.save("George Mason University", location)

    assert store.get("George Mason University") == location
    # Case/whitespace-insensitive lookup, not just an exact-string match.
    assert store.get("  george mason university  ") == location


def test_save_survives_a_restart():
    # Same "simulate a restart" shape as test_store_persistence.py's own
    # RequestStore acceptance test: a second, independent session factory
    # pointed at the same database still sees what the first one wrote.
    first = _fresh_store()
    first.save("Reston Town Center", Location(lat=38.9586, lng=-77.3570))

    second = _fresh_store()
    assert second.get("Reston Town Center") == Location(lat=38.9586, lng=-77.3570)


def test_save_overwrites_an_existing_row_instead_of_erroring():
    store = _fresh_store()
    store.save("Herndon", Location(lat=1.0, lng=2.0))
    store.save("Herndon", Location(lat=38.9696, lng=-77.3861))

    assert store.get("Herndon") == Location(lat=38.9696, lng=-77.3861)

    engine = create_engine(os.environ["DATABASE_URL"], future=True)
    with engine.connect() as connection:
        count = connection.execute(
            text(
                "SELECT count(*) FROM geocode_cache WHERE normalized_query = :key"
            ),
            {"key": normalize_place_name("Herndon")},
        ).scalar_one()
    engine.dispose()
    assert count == 1


@patch("app.geocoding._wait_for_rate_limit")
@patch("app.geocoding.httpx.get")
def test_geocode_place_skips_nominatim_and_the_rate_limiter_on_a_cache_hit(
    mock_get, mock_wait
):
    cache = _fresh_store()
    cache.save("GMU", Location(lat=38.8462, lng=-77.3064))

    location = geocode_place("gmu", cache=cache)

    assert location == Location(lat=38.8462, lng=-77.3064)
    mock_get.assert_not_called()
    mock_wait.assert_not_called()


@patch("app.geocoding._wait_for_rate_limit")
@patch("app.geocoding.httpx.get")
def test_geocode_place_falls_through_to_nominatim_on_a_cache_miss_and_saves_it(
    mock_get, mock_wait
):
    cache = _fresh_store()
    response = MagicMock()
    response.json.return_value = [{"lat": "38.9586", "lon": "-77.3570"}]
    response.raise_for_status.return_value = None
    mock_get.return_value = response

    location = geocode_place("Reston Town Center", cache=cache)

    assert location == Location(lat=38.9586, lng=-77.3570)
    mock_get.assert_called_once()
    mock_wait.assert_called_once()
    assert cache.get("Reston Town Center") == location
