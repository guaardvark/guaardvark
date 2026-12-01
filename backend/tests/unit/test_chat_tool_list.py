"""The tool list the chat model reads: whole sentences and visible choices."""

from backend.services.agent_tools import BaseTool, ToolParameter, ToolRegistry
from backend.services.unified_chat_engine import (
    _TOOL_LINE_CHARS,
    _TOOL_SIGNATURE_RE,
    build_concise_tool_list,
)


def _line(**attrs):
    tool = type("T", (BaseTool,), {"name": "t", "description": "d", **attrs})()
    registry = ToolRegistry()
    registry.register(tool)
    return build_concise_tool_list(registry, [tool.name])


def test_a_summary_is_used_as_written():
    assert _line(chat_summary="Short rule. Second rule.").endswith(" - Short rule. Second rule.")


def test_a_long_description_ends_on_a_sentence_not_a_cut_word():
    text = "Generate a new image from a text prompt on this machine. " + "It returns a URL to poll. " * 12
    line = _line(description=text)
    shown = line.split(" - ", 1)[1]
    assert shown.endswith(".") and len(shown) <= _TOOL_LINE_CHARS and text.startswith(shown)


def test_an_overlong_opening_sentence_ends_at_a_clause_outside_brackets():
    text = ("Compose one page with Guaardvark's local model and return it (a single row; no header: "
            "ID, title, content) as text: " + "more detail, " * 20 + "end.")
    shown = _line(description=text).split(" - ", 1)[1]
    assert shown == "Compose one page with Guaardvark's local model and return it."


def test_short_choices_stand_in_for_the_type_and_long_ones_do_not():
    line = _line(parameters={
        "action": ToolParameter(name="action", type="string", enum=["play", "pause", "stop"]),
        "name": ToolParameter(name="name", type="string", required=False,
                              enum=[f"log_{i}.log" for i in range(30)]),
    })
    assert "t(action:play|pause|stop, name:string?)" in line
    assert _TOOL_SIGNATURE_RE.match(line)
