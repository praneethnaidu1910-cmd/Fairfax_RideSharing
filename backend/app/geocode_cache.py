"""Postgres-backed cache of resolved place names (docs/BUILD_PLAN.md's
Phase 7 bullet: "cache geocode results in Postgres"). Sits in front of
app/geocoding.py's real Nominatim call -- a cache hit means a rider
re-typing "GMU" five minutes after someone else already did never touches
the network, and never pays geocoding.py's own 1-request/second throttle
either, which is the actual point: a popular place name shouldn't be the
thing that makes every *other* geocode request this process makes wait
longer.

Schema lives in migrations/, applied with `alembic upgrade head`, same as
app/store.py's RideRequestORM -- not Base.metadata.create_all().
"""

from datetime import datetime
from typing import Optional

from sqlalchemy.orm import sessionmaker

from app.models import GeocodeCacheORM
from app.schemas import Location


def normalize_place_name(place_name: str) -> str:
    """Case/whitespace-insensitive cache key -- "GMU", " gmu ", and "Gmu"
    are the same place to Nominatim's own query string, so they should be
    the same row here too, not three separate cache misses."""
    return " ".join(place_name.split()).lower()


class GeocodeCacheStore:
    def __init__(self, session_factory: sessionmaker) -> None:
        self._session_factory = session_factory

    def get(self, place_name: str) -> Optional[Location]:
        key = normalize_place_name(place_name)
        with self._session_factory() as session:
            row = session.get(GeocodeCacheORM, key)
            return Location(lat=row.lat, lng=row.lng) if row is not None else None

    def save(self, place_name: str, location: Location) -> None:
        key = normalize_place_name(place_name)
        with self._session_factory() as session:
            row = session.get(GeocodeCacheORM, key)
            if row is None:
                session.add(
                    GeocodeCacheORM(
                        normalized_query=key,
                        lat=location.lat,
                        lng=location.lng,
                        created_at=datetime.utcnow(),
                    )
                )
            else:
                row.lat = location.lat
                row.lng = location.lng
            session.commit()
