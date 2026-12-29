"""Mattermost chat by REST polling, registered as chat type `mattermost`."""

from __future__ import annotations

import json
import re
from typing import Annotated, Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints

from magister.adapters.base import AdapterError, ChatEvent
from magister.adapters.http import JsonClient

MAX_MESSAGE = 16000
TRUNCATED = "\n…[truncated]"


ChannelId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9]{1,64}$")]


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str = Field(pattern=r"^https?://[^/@\s]+(/[^?#@\s]*)?$")
    team: str | None = None
    channel_ids: tuple[ChannelId, ...] = Field(min_length=1)
    bot_username: str | None = Field(
        default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$"
    )


class MattermostAdapter:
    def __init__(
        self,
        options: Options,
        token: SecretStr,
        cursor: str = "",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.options = options
        secret = token.get_secret_value()
        self._http = JsonClient(
            options.url,
            {"Authorization": f"Bearer {secret}"},
            secrets=(secret,),
            transport=transport,
        )
        self._positions = _decode(cursor)
        self._bot_id = ""
        self._bot_name = ""
        self._names: dict[str, str] = {}
        self._mention: re.Pattern[str] | None = None

    @property
    def cursor(self) -> str:
        if not self._positions:
            return ""
        return json.dumps(
            self._positions, separators=(",", ":"), sort_keys=True
        )

    def poll(self) -> list[ChatEvent]:
        self._identify()
        positions: dict[str, list[Any]] = {}
        events: list[tuple[int, str, ChatEvent]] = []
        for channel in self.options.channel_ids:
            known = self._positions.get(channel)
            if known is None:
                # Starting position only: never replay old history.
                positions[channel] = self._latest(channel)
                continue
            positions[channel], found = self._poll_channel(channel, known)
            events.extend(found)
        # Only after every channel succeeded, so a failure repeats the poll.
        self._positions = positions
        events.sort(key=lambda item: item[:2])
        return [event for _, _, event in events]

    def post(self, channel_id: str, thread_id: str, markdown: str) -> str:
        message = markdown
        if len(message) > MAX_MESSAGE:
            message = message[: MAX_MESSAGE - len(TRUNCATED)] + TRUNCATED
        body = {
            "channel_id": channel_id,
            "root_id": thread_id,
            "message": message,
        }
        created = self._http.request("POST", "/api/v4/posts", json=body)
        if not isinstance(created, dict) or not created.get("id"):
            raise AdapterError("POST /api/v4/posts: unexpected response")
        return str(created["id"])

    def _identify(self) -> None:
        if self._mention is not None:
            return
        me = self._http.request("GET", "/api/v4/users/me")
        if (
            not isinstance(me, dict)
            or not me.get("id")
            or not me.get("username")
        ):
            raise AdapterError("GET /api/v4/users/me: unexpected response")
        self._bot_id = str(me["id"])
        self._bot_name = self.options.bot_username or str(me["username"])
        name = re.escape(self._bot_name)
        # A trailing dot ends a sentence unless a name character follows it.
        self._mention = re.compile(
            rf"(?<![\w@.-])@{name}(?![\w-]|\.\w)[,:]?[ \t]*", re.IGNORECASE
        )

    def _latest(self, channel: str) -> list[Any]:
        path = f"/api/v4/channels/{channel}/posts"
        found = self._http.request("GET", path, params={"per_page": 1})
        posts = _posts(found, path)
        if posts:
            newest = max(posts, key=lambda p: p["create_at"])
            return [newest["create_at"], [newest["id"]]]
        # Nothing to replay, and no local clock to trust against the server's.
        return [1, []]

    def _poll_channel(
        self, channel: str, known: list[Any]
    ) -> tuple[list[Any], list[tuple[int, str, ChatEvent]]]:
        last, seen = int(known[0]), set(known[1])
        path = f"/api/v4/channels/{channel}/posts"
        payload = self._http.request("GET", path, params={"since": last})
        newest, newest_ids = last, set(seen)
        found: list[tuple[int, str, ChatEvent]] = []
        # `since` selects by update time, so edited old posts come back too:
        # a post is new only if created at or after the cursor.
        for post in sorted(
            _posts(payload, path), key=lambda p: (p["create_at"], p["id"])
        ):
            created = post["create_at"]
            if created < last or (created == last and post["id"] in seen):
                continue
            if created > newest:
                newest, newest_ids = created, set()
            newest_ids.add(post["id"])
            event = self._event(channel, post)
            if event is not None:
                found.append((created, post["id"], event))
        return [newest, sorted(newest_ids)], found

    def _event(self, channel: str, post: dict[str, Any]) -> ChatEvent | None:
        sender = str(post.get("user_id", ""))
        message = str(post.get("message", ""))
        if (
            post.get("type")
            or post.get("delete_at")
            or not sender
            or sender == self._bot_id
            or self._mention is None
            or not self._mention.search(message)
        ):
            return None
        return ChatEvent(
            event_id=str(post["id"]),
            channel_id=channel,
            thread_id=str(post.get("root_id") or post["id"]),
            sender_id=sender,
            sender_name=self._name(sender),
            text=self._mention.sub("", message).strip(),
        )

    def _name(self, user_id: str) -> str:
        if user_id not in self._names:
            try:
                user = self._http.request("GET", f"/api/v4/users/{user_id}")
                name = str(user["username"])
            except AdapterError, KeyError, TypeError:
                # Cosmetic only: authorization uses the id.
                return user_id
            self._names[user_id] = name
        return self._names[user_id]


def _decode(cursor: str) -> dict[str, list[Any]]:
    if not cursor:
        return {}
    try:
        raw = json.loads(cursor)
        return {
            str(channel): [int(entry[0]), [str(i) for i in entry[1]]]
            for channel, entry in raw.items()
        }
    except ValueError, TypeError, AttributeError, IndexError:
        raise AdapterError("invalid Mattermost cursor") from None


def _posts(payload: Any, path: str) -> list[dict[str, Any]]:
    try:
        posts = payload["posts"]
        return [
            {**post, "id": str(post["id"]), "create_at": int(post["create_at"])}
            for post in posts.values()
        ]
    except KeyError, TypeError, ValueError, AttributeError:
        raise AdapterError(f"GET {path}: unexpected response") from None
