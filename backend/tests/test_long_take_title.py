"""A take's name: set by a person at any time and kept through every plan made after it."""
import pytest

from backend.services import long_shot as shot


@pytest.fixture()
def root(monkeypatch, tmp_path):
    monkeypatch.setattr(shot, "root_dir", lambda: tmp_path)
    return tmp_path


def test_a_name_given_at_creation_is_kept(root):
    p = shot.create("a valley at night", 10, title="  The standoff  ")
    assert p["title"] == "The standoff" and p["title_by_hand"]


def test_a_take_can_be_named_before_it_is_planned(root):
    p = shot.create("a valley at night", 10)
    p = shot.update_plan(p["id"], {"title": "The standoff"})
    assert p["title"] == "The standoff" and p["title_by_hand"]
    assert p["plan"] is None


def test_renaming_a_planned_take_names_its_plan_too(root):
    p = shot.create("a valley at night", 10)
    p.update(status="planned", plan=dict(title="Planner's name", move="other", motion="", look="", camera="",
                                         keyframes=[], segments=[]))
    shot.save(p)
    p = shot.update_plan(p["id"], {"title": "The standoff"})
    assert p["title"] == p["plan"]["title"] == "The standoff"


def test_a_blank_name_changes_nothing(root):
    p = shot.create("a valley at night", 10, title="The standoff")
    p = shot.update_plan(p["id"], {"title": "   "})
    assert p["title"] == "The standoff"
