from __future__ import annotations

import json

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from magister.adapters.base import AdapterError
from magister.adapters.mattermost import (
    MAX_MESSAGE,
    MattermostAdapter,
    Options,
)
from tests.fakes_mattermost import (
    ALICE,
    BOB,
    BOT,
    BOT_ID,
    CHANNEL,
    OTHER,
    TOKEN,
    URL,
    Server,
)


def test_first_poll_does_not_replay_history() -> None:
    server = Server()
    server.add(f"@{BOT} old request")
    adapter = server.adapter()
    assert adapter.poll() == []
    assert adapter.cursor
    assert adapter.poll() == []
    new = server.add(f"@{BOT} new request")
    [event] = adapter.poll()
    assert event.event_id == new["id"]


def test_first_poll_in_an_empty_channel_does_not_depend_on_the_clock() -> None:
    server = Server()
    adapter = server.adapter()
    assert adapter.poll() == []
    assert json.loads(adapter.cursor) == {CHANNEL: [1, []]}
    post = server.add(f"@{BOT} first ever")
    assert [e.event_id for e in adapter.poll()] == [post["id"]]


def test_event_fields_and_mention_stripping() -> None:
    server = Server()
    adapter = server.adapter()
    adapter.poll()
    root = server.add(f"@{BOT} do the thing\nline two")
    reply = server.add(
        f"please @{BOT}: retry, thanks", user=BOB, root=root["id"]
    )
    first, second = adapter.poll()
    assert first.event_id == root["id"]
    assert (first.channel_id, first.thread_id) == (CHANNEL, root["id"])
    assert (first.sender_id, first.sender_name) == (ALICE, "alice")
    assert first.text == "do the thing\nline two"
    assert second.thread_id == root["id"]
    assert (second.sender_id, second.sender_name) == (BOB, "bob")
    assert second.text == "please retry, thanks"
    assert second.event_id == reply["id"]


def test_only_real_mentions_of_the_bot_count() -> None:
    server = Server()
    adapter = server.adapter()
    adapter.poll()
    server.add("no mention")
    server.add(f"mail me@{BOT}.example")
    server.add(f"@{BOT}extra not me")
    server.add(f"@{BOT}.other not me")
    server.add(f"hello @{BOT.upper()}.")
    server.add(f"@{BOT} own post", user=BOT_ID)
    server.add(f"@{BOT} joined", type="system_join_channel")
    server.add(f"@{BOT} deleted", delete_at=5)
    [event] = adapter.poll()
    assert event.text == "hello ."


def test_bot_username_option_overrides_the_server_name() -> None:
    server = Server()
    adapter = server.adapter(bot_username="helper")
    adapter.poll()
    server.add(f"@{BOT} hi")
    server.add("@helper hi")
    [event] = adapter.poll()
    assert event.text == "hi"


def test_cursor_round_trip_gives_no_duplicates() -> None:
    server = Server()
    adapter = server.adapter()
    adapter.poll()
    first = server.add(f"@{BOT} one")
    assert [e.event_id for e in adapter.poll()] == [first["id"]]
    assert adapter.poll() == []

    resumed = server.adapter(cursor=adapter.cursor)
    assert resumed.poll() == []
    second = server.add(f"@{BOT} two")
    assert [e.event_id for e in resumed.poll()] == [second["id"]]
    assert [
        e.event_id for e in server.adapter(cursor=resumed.cursor).poll()
    ] == []


def test_posts_in_the_same_millisecond_are_neither_lost_nor_repeated() -> None:
    server = Server()
    adapter = server.adapter()
    adapter.poll()
    stamp = server.clock + 50
    a = server.add(f"@{BOT} a", at=stamp)
    assert [e.event_id for e in adapter.poll()] == [a["id"]]
    b = server.add(f"@{BOT} b", at=stamp)
    assert [e.event_id for e in adapter.poll()] == [b["id"]]
    assert adapter.poll() == []


def test_edited_old_posts_are_not_new() -> None:
    server = Server()
    adapter = server.adapter()
    adapter.poll()
    post = server.add(f"@{BOT} one")
    adapter.poll()
    server.add("later chatter")
    adapter.poll()
    server.edit(post["id"], f"@{BOT} one, edited")
    assert adapter.poll() == []


def test_events_are_ordered_oldest_first_across_channels() -> None:
    server = Server()
    adapter = server.adapter(channels=(CHANNEL, OTHER))
    adapter.poll()
    a = server.add(f"@{BOT} a", channel=OTHER)
    b = server.add(f"@{BOT} b", channel=CHANNEL)
    c = server.add(f"@{BOT} c", channel=OTHER)
    events = adapter.poll()
    assert [e.event_id for e in events] == [a["id"], b["id"], c["id"]]
    assert [e.channel_id for e in events] == [OTHER, CHANNEL, OTHER]


def test_a_channel_added_later_starts_without_replay() -> None:
    server = Server()
    adapter = server.adapter()
    adapter.poll()
    server.add(f"@{BOT} history", channel=OTHER)
    wider = server.adapter(cursor=adapter.cursor, channels=(CHANNEL, OTHER))
    assert wider.poll() == []
    fresh = server.add(f"@{BOT} fresh", channel=OTHER)
    assert [e.event_id for e in wider.poll()] == [fresh["id"]]


def test_failed_poll_keeps_the_cursor_so_nothing_is_lost() -> None:
    server = Server()
    adapter = server.adapter()
    adapter.poll()
    before = adapter.cursor
    post = server.add(f"@{BOT} one")
    server.failures[f"/api/v4/channels/{CHANNEL}/posts"] = 500
    with pytest.raises(AdapterError):
        adapter.poll()
    assert adapter.cursor == before
    server.failures.clear()
    assert [e.event_id for e in adapter.poll()] == [post["id"]]


def test_unknown_sender_falls_back_to_the_id() -> None:
    server = Server()
    adapter = server.adapter()
    adapter.poll()
    server.add(f"@{BOT} hi", user="x" * 26)
    [event] = adapter.poll()
    assert event.sender_name == "x" * 26


def test_user_names_are_cached() -> None:
    server = Server()
    adapter = server.adapter()
    adapter.poll()
    server.add(f"@{BOT} a")
    server.add(f"@{BOT} b")
    adapter.poll()
    lookups = [r for r in server.requests if r[1] == f"/api/v4/users/{ALICE}"]
    assert len(lookups) == 1


def test_post_in_thread_and_truncation() -> None:
    server = Server()
    adapter = server.adapter()
    post_id = adapter.post(CHANNEL, "root1", "hello")
    assert server.posts[post_id]["root_id"] == "root1"
    assert server.posts[post_id]["message"] == "hello"
    adapter.post(CHANNEL, "", "x" * 20000)
    posted = [r[3] for r in server.requests if r[0] == "POST"]
    assert posted[0] == {
        "channel_id": CHANNEL,
        "root_id": "root1",
        "message": "hello",
    }
    assert len(posted[1]["message"]) == MAX_MESSAGE
    assert posted[1]["root_id"] == ""


def test_errors_hide_the_token() -> None:
    server = Server()
    server.failures["/api/v4/posts"] = 500
    with pytest.raises(AdapterError) as failure:
        server.adapter().post(CHANNEL, "", "x")
    assert TOKEN not in str(failure.value)
    assert str(failure.value) == "POST /api/v4/posts returned 500: no ***"

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(request.headers["Authorization"])

    options = Options(url=URL, channel_ids=(CHANNEL,))
    adapter = MattermostAdapter(
        options, SecretStr(TOKEN), transport=httpx.MockTransport(down)
    )
    with pytest.raises(AdapterError) as failure:
        adapter.poll()
    assert str(failure.value) == "GET /api/v4/users/me failed: ConnectError"


def test_auth_error() -> None:
    server = Server()
    server.failures["/api/v4/users/me"] = 401
    with pytest.raises(
        AdapterError, match="invalid token or missing permission"
    ):
        server.adapter().poll()


def test_invalid_cursor_and_options() -> None:
    with pytest.raises(AdapterError, match="invalid Mattermost cursor"):
        Server().adapter(cursor="not json")
    with pytest.raises(ValidationError):
        Options(url=URL, channel_ids=())
    with pytest.raises(ValidationError):
        Options(url=URL, channel_ids=("bad/id",))
    with pytest.raises(ValidationError):
        Options(url="ws://chat", channel_ids=(CHANNEL,))
