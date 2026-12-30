"""Wire the services and run the chat loop."""

from __future__ import annotations

import contextlib
import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass

from langchain_core.language_models import BaseChatModel

from magister import agent, credentials
from magister.adapters import registry
from magister.adapters.base import AdapterError, ChatEvent
from magister.config import MagisterConfig
from magister.git import Git
from magister.operations import Magister, Services
from magister.sandbox import Sandbox
from magister.store import Store
from magister.telemetry import ENDPOINT_ENV, Telemetry
from magister.workspace import Workspace

log = logging.getLogger("magister")
CURSOR_KEY = "chat_cursor"

Handler = Callable[[Magister, ChatEvent], object]


def build_telemetry(
    config: MagisterConfig, workspace: Workspace
) -> Telemetry | None:
    if not config.telemetry.enabled:
        return None
    return Telemetry(
        workspace.clone,
        workspace.log_dir,
        config.telemetry.endpoint or os.environ.get(ENDPOINT_ENV, ""),
    )


def build_services(config: MagisterConfig) -> Services:
    workspace = Workspace(config.project.clone)
    store = Store(workspace.db_path)
    git = Git(workspace.clone, pin=workspace.git_pin)
    git.record_config()
    git.ensure_exclude()
    chat = registry.build_chat(
        config.chat.model_dump(),
        credentials.token("chat"),
        cursor=store.meta(CURSOR_KEY) or "",
    )
    tracker = registry.build_tracker(
        config.tracker.model_dump(), credentials.token("tracker")
    )
    forge = registry.build_forge(
        config.forge.model_dump(), credentials.token("forge")
    )
    sandbox = Sandbox(
        workspace.clone,
        config.project.sandbox,
        workshop=config.project.workshop,
        log_dir=workspace.log_dir,
        telemetry=build_telemetry(config, workspace),
    )
    return Services(
        config=config,
        workspace=workspace,
        store=store,
        sandbox=sandbox,
        git=git,
        chat=chat,
        tracker=tracker,
        forge=forge,
    )


def agent_handler(config: MagisterConfig) -> Handler:
    model: BaseChatModel = agent.chat_model(
        config.agent, credentials.token("llm")
    )

    def handle(magister: Magister, event: ChatEvent) -> object:
        return agent.handle(magister, event, model, config.agent.max_steps)

    return handle


@dataclass
class Loop:
    magister: Magister
    handler: Handler

    def once(self) -> int:
        """Handle every new event once; returns how many were handled."""
        services = self.magister.s
        events = services.chat.poll()
        services.store.set_meta(CURSOR_KEY, services.chat.cursor)
        handled = 0
        for event in events:
            key = f"event:{event.event_id}"
            found = services.store.operation(key)
            if found is not None:
                # A crash mid-event must not replay a side effect.
                continue
            services.store.begin(key, "-")
            try:
                self.handler(self.magister, event)
            except Exception as error:  # one bad event must not stop the loop
                log.exception("event %s failed", event.event_id)
                with contextlib.suppress(AdapterError):
                    self.magister.reply(
                        event,
                        f"Internal error ({type(error).__name__}); "
                        "the operator log has details.",
                    )
            services.store.finish(key)
            handled += 1
        return handled

    def forever(self, poll_seconds: float) -> None:
        for note in self.magister.recover():
            log.info("recovery: %s", note)
        while True:
            try:
                self.once()
            except AdapterError as error:
                log.warning("chat poll failed: %s", error)
            time.sleep(poll_seconds)
