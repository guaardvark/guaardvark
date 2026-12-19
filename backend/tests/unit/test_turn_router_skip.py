"""A brain branch that turns a message down at run time is skipped, and the
turn is decided again without it: the next branch in the same order."""
from __future__ import annotations

import pytest

from backend.services import turn_router as tr
from backend.services.agent_brain import AgentBrain
from backend.tests.fixtures.turn_router import harness

ROWS = harness.load_corpus()


def _rows(route: str, handler: str, limit: int = 25):
    return [r for r in ROWS if r["expected"]["route"] == route
            and r["expected"].get("handler") == handler][:limit]


@pytest.fixture
def image_dir(tmp_path):
    return str(tmp_path)


@pytest.mark.parametrize("row", _rows("screen_task", "brain"), ids=lambda r: r["id"])
def test_a_declined_screen_task_goes_to_the_next_branch(row, image_dir):
    turn = harness.router_turn(row, image_dir)
    assert turn.route is tr.Route.SCREEN_TASK
    route, args = tr.legacy_route(row["message"], row.get("options"), turn.facts,
                                  skip=frozenset({"screen_task"}))
    assert route is not tr.Route.SCREEN_TASK
    assert args.get("handler") in ("engine", "reflex", "brain")
    assert AgentBrain._brain_branch(turn, row["message"], row.get("options"), None,
                                    {"screen_task"}) == (route, args)


@pytest.mark.parametrize("row", _rows("media_control", "reflex"), ids=lambda r: r["id"])
def test_a_failed_reflex_goes_to_the_engine(row, image_dir):
    turn = harness.router_turn(row, image_dir)
    route, args = tr.legacy_route(row["message"], row.get("options"), turn.facts,
                                  skip=frozenset({"reflex"}))
    assert args.get("handler") != "reflex"


@pytest.mark.parametrize("row", _rows("direct_tool", "brain"), ids=lambda r: r["id"])
def test_a_direct_tool_that_raised_is_left_to_the_engine(row, image_dir):
    turn = harness.router_turn(row, image_dir)
    route, args = tr.legacy_route(row["message"], row.get("options"), turn.facts,
                                  skip=frozenset({"direct_tool"}))
    assert not (route is tr.Route.DIRECT_TOOL and args.get("handler") == "brain")


def test_nothing_skipped_is_the_decision_itself(image_dir):
    turn = harness.router_turn(ROWS[0], image_dir)
    assert AgentBrain._brain_branch(turn, ROWS[0]["message"], None, None, set()) == (turn.route, turn.route_args)


def test_a_turn_with_no_decision_is_plain_chat():
    route, args = AgentBrain._brain_branch(None, "hello", {}, None, set())
    assert route is tr.Route.CHAT
    assert args["handler"] == "engine" and args["brain_route"] == "chat" and args["image"] is False
