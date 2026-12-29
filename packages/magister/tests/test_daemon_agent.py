from __future__ import annotations

from typing import Any

from langchain_core.language_models.fake_chat_models import (
    GenericFakeChatModel,
)
from langchain_core.messages import AIMessage

from magister import agent
from magister.daemon import Loop
from magister.tools import build_tools
from tests.conftest import World, event
from tests.core_fakes import STRANGER, plan_payload, status


class ScriptedModel(GenericFakeChatModel):
    """Replays tool calls; `bind_tools` is a no-op for the fake."""

    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        return self


def _model(*messages: AIMessage) -> ScriptedModel:
    return ScriptedModel(messages=iter(messages))


def _call(name: str, args: dict[str, Any], i: int = 0) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": f"call-{i}"}],
    )


def test_tools_have_schemas_and_hide_identity(world: World) -> None:
    tools = {t.name: t for t in build_tools(world.magister, event("help"))}
    assert "start_session" in tools and "address_pr" in tools
    for tool in tools.values():
        fields = set(tool.args)
        assert not fields & {"sender_id", "sha", "branch", "user", "path"}
    assert set(tools["decide_plan"].args) == {"action", "ticket_id"}


def test_denied_comes_back_as_text(world: World) -> None:
    world.tracker.add("PROJ-1")
    tools = {
        t.name: t
        for t in build_tools(world.magister, event("run", sender=STRANGER))
    }
    out = tools["start_session"].invoke({"ticket_id": "PROJ-1"})
    assert out.startswith("DENIED:")
    assert world.store.get("PROJ-1") is None


def test_agent_drives_tools_end_to_end(world: World) -> None:
    world.tracker.add("PROJ-1")
    world.sandbox.answers.append(
        status("proj-1", "gate", gate="task_approval", payload=plan_payload())
    )
    model = _model(
        _call("get_request", {}, 0),
        _call("start_session", {"ticket_id": "PROJ-1"}, 1),
        _call("present_plan", {"ticket_id": "PROJ-1"}, 2),
        AIMessage(content="Plan posted."),
    )
    agent.handle(world.magister, event("run PROJ-1"), model, max_steps=30)
    assert world.sandbox.starts
    assert "plan ready for review" in world.chat.text()


def test_agent_has_skills_and_cannot_write_files(world: World) -> None:
    model = _model(
        _call("write_file", {"file_path": "/skills/x.md", "content": "x"}, 0),
        _call("read_file", {"file_path": "/skills/plan-auditor/SKILL.md"}, 1),
        AIMessage(content="done"),
    )
    result = agent.handle(world.magister, event("help"), model, max_steps=30)
    tool_messages = [m for m in result["messages"] if m.type == "tool"]
    assert "denied" in str(tool_messages[0].content).lower()
    assert "Plan review" in str(tool_messages[1].content)
    assert not (agent.agent_dir() / "skills" / "x.md").exists()


def test_loop_handles_each_event_once(world: World) -> None:
    seen: list[str] = []

    def handler(_m: Any, ev: Any) -> None:
        seen.append(ev.event_id)
        if ev.event_id == "e2":
            raise RuntimeError("boom")

    loop = Loop(world.magister, handler)
    world.chat.events = [event("a", event_id="e1"), event("b", event_id="e2")]
    assert loop.once() == 2
    assert "Internal error (RuntimeError)" in world.chat.text()
    world.chat.events = [event("a", event_id="e1")]
    assert loop.once() == 0
    assert seen == ["e1", "e2"]
    assert world.store.meta("chat_cursor") == "e1"
