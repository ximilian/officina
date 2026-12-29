"""The Deep Agent: instructions, lazily loaded skills and the guarded tools."""

from __future__ import annotations

from importlib import resources
from pathlib import Path
from typing import Any

from deepagents import create_deep_agent
from deepagents.backends import FilesystemBackend
from deepagents.middleware.filesystem import FilesystemPermission
from langchain_core.language_models import BaseChatModel
from pydantic import SecretStr

from magister.adapters.base import ChatEvent
from magister.config import AgentConfig
from magister.operations import Magister
from magister.tools import build_tools

OPENROUTER_URL = "https://openrouter.ai/api/v1"


def agent_dir() -> Path:
    return Path(str(resources.files("magister") / "agent"))


def instructions() -> str:
    return (agent_dir() / "instructions.md").read_text(encoding="utf-8")


def chat_model(config: AgentConfig, api_key: SecretStr) -> BaseChatModel:
    from langchain_openai import ChatOpenAI

    base_url = config.base_url or (
        OPENROUTER_URL if config.provider == "openrouter" else None
    )
    return ChatOpenAI(
        model=config.model,
        api_key=api_key,
        base_url=base_url,
        temperature=config.temperature,
        timeout=120,
        max_retries=2,
    )


def build_agent(
    magister: Magister, event: ChatEvent, model: BaseChatModel
) -> Any:
    # The agent may read its skills and nothing else; the bundled
    # directory is the backend's whole (virtual) filesystem.
    backend = FilesystemBackend(root_dir=agent_dir(), virtual_mode=True)
    return create_deep_agent(
        model=model,
        tools=build_tools(magister, event),
        system_prompt=instructions(),
        skills=["/skills/"],
        backend=backend,
        permissions=[
            FilesystemPermission(
                operations=["write"], paths=["/**"], mode="deny"
            )
        ],
        name="magister",
    )


def handle(
    magister: Magister,
    event: ChatEvent,
    model: BaseChatModel,
    max_steps: int,
) -> Any:
    agent = build_agent(magister, event, model)
    return agent.invoke(
        {"messages": [{"role": "user", "content": _prompt(event)}]},
        config={"recursion_limit": max_steps},
    )


def _prompt(event: ChatEvent) -> str:
    # The message is quoted as data; the sender identity is in the tools.
    return (
        "A chat message mentioning you arrived. Handle it.\n\n"
        f"<message from={event.sender_name!r}>\n{event.text[:4000]}\n</message>"
    )
