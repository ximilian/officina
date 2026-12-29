"""A stateful stand-in for the Mattermost REST API (posts and users)."""

from __future__ import annotations

import itertools
import json
import re
from typing import Any

import httpx
from pydantic import SecretStr

from magister.adapters.mattermost import MattermostAdapter, Options

URL = "https://chat.example.com"
TOKEN = "s3cret-chat-token"
CHANNEL = "c" * 26
OTHER = "d" * 26
BOT_ID = "b" * 26
BOT = "magister"
USERS = {BOT_ID: BOT, "u1" + "a" * 24: "alice", "u2" + "a" * 24: "bob"}
ALICE, BOB = list(USERS)[1:]
START = 1_700_000_000_000


class Server:
    def __init__(self) -> None:
        self.posts: dict[str, dict[str, Any]] = {}
        self.requests: list[tuple[str, str, dict[str, str], Any]] = []
        self.failures: dict[str, int] = {}
        self.clock = START
        self._ids = itertools.count(1)

    def adapter(
        self,
        cursor: str = "",
        channels: tuple[str, ...] = (CHANNEL,),
        bot_username: str | None = None,
    ) -> MattermostAdapter:
        options = Options(
            url=URL, channel_ids=channels, bot_username=bot_username
        )
        return MattermostAdapter(
            options, SecretStr(TOKEN), cursor, httpx.MockTransport(self)
        )

    def add(
        self,
        message: str,
        user: str = ALICE,
        channel: str = CHANNEL,
        root: str = "",
        at: int | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        self.clock += 10
        number = next(self._ids)
        created = at if at is not None else self.clock
        post = {
            "id": f"p{number:025d}",
            "create_at": created,
            "update_at": created,
            "delete_at": 0,
            "user_id": user,
            "channel_id": channel,
            "root_id": root,
            "message": message,
            "type": "",
        } | extra
        self.posts[post["id"]] = post
        return post

    def edit(self, post_id: str, message: str) -> None:
        self.clock += 10
        self.posts[post_id].update(message=message, update_at=self.clock)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        path = request.url.path
        params = dict(request.url.params)
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, path, params, body))
        if path in self.failures:
            return httpx.Response(
                self.failures[path], json={"message": f"no {TOKEN}"}
            )
        if path == "/api/v4/users/me":
            return httpx.Response(200, json={"id": BOT_ID, "username": BOT})
        if found := re.fullmatch(r"/api/v4/users/(\w+)", path):
            if found[1] not in USERS:
                return httpx.Response(404, json={"message": "no such user"})
            return httpx.Response(
                200, json={"id": found[1], "username": USERS[found[1]]}
            )
        if request.method == "POST" and path == "/api/v4/posts":
            post = self.add(
                body["message"], BOT_ID, body["channel_id"], body["root_id"]
            )
            return httpx.Response(201, json=post)
        found = re.fullmatch(r"/api/v4/channels/(\w+)/posts", path)
        assert found, path
        posts = [p for p in self.posts.values() if p["channel_id"] == found[1]]
        if "since" in params:
            posts = [p for p in posts if p["update_at"] >= int(params["since"])]
        else:
            posts.sort(key=lambda p: -p["create_at"])
            posts = posts[: int(params.get("per_page", 60))]
        ordered = sorted(posts, key=lambda p: -p["create_at"])
        return httpx.Response(
            200,
            json={
                "order": [p["id"] for p in ordered],
                "posts": {p["id"]: p for p in ordered},
            },
        )
