"""app/notify.py's own Postgres LISTEN/NOTIFY bridge -- the plumbing
app/matcher_main.py and app/live_matching.py build Phase 3's cross-process
fan-out on top of (tests/test_live_matching_replicas.py exercises the
whole pipeline through those two modules; this file is the lower-level
unit coverage for notify()/PostgresListener themselves)."""

import asyncio
import os

import pytest

from app.db import make_session_factory
from app.notify import PostgresListener, notify


@pytest.mark.asyncio
async def test_a_listener_receives_a_notify_sent_on_its_channel():
    session_factory = make_session_factory()
    async with PostgresListener(
        os.environ["DATABASE_URL"], ["test_channel_one"]
    ) as listener:
        messages = listener.messages()
        await asyncio.to_thread(notify, session_factory, "test_channel_one", "hello")
        channel, payload = await asyncio.wait_for(messages.__anext__(), timeout=5)
    assert channel == "test_channel_one"
    assert payload == "hello"


@pytest.mark.asyncio
async def test_a_listener_only_ever_sees_its_own_subscribed_channels():
    session_factory = make_session_factory()
    async with PostgresListener(
        os.environ["DATABASE_URL"], ["test_channel_a"]
    ) as listener:
        messages = listener.messages()
        await asyncio.to_thread(
            notify, session_factory, "test_channel_unrelated", "not for us"
        )
        await asyncio.to_thread(notify, session_factory, "test_channel_a", "for us")
        channel, payload = await asyncio.wait_for(messages.__anext__(), timeout=5)
    # Only the second NOTIFY ever arrives -- this connection never issued
    # `LISTEN test_channel_unrelated;`, so Postgres never delivers it here
    # at all (not a filtering step this code does itself).
    assert (channel, payload) == ("test_channel_a", "for us")


@pytest.mark.asyncio
async def test_a_listener_receives_several_notifies_in_order():
    session_factory = make_session_factory()
    async with PostgresListener(
        os.environ["DATABASE_URL"], ["test_channel_seq"]
    ) as listener:
        for value in ("first", "second", "third"):
            await asyncio.to_thread(notify, session_factory, "test_channel_seq", value)
        received = []
        messages = listener.messages()
        for _ in range(3):
            _channel, payload = await asyncio.wait_for(messages.__anext__(), timeout=5)
            received.append(payload)
    assert received == ["first", "second", "third"]
