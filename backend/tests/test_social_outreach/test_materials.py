"""The materials bin: what is in it, what may be offered, and how a pick is kept.

The real module runs against the in-memory database and a profile in a temp
file; the model is a stand-in that answers with a fixed choice.
"""

from __future__ import annotations

import json

import pytest

from backend.models import SocialOutreachLog, db
from backend.services.social_outreach import materials, post_guard

THREAD = "https://www.reddit.com/r/x/comments/abc/t/"


@pytest.fixture(autouse=True)
def _profile(outreach_profile):
    """The filled profile: a site, a repo and one video."""


def choose(number, why="because"):
    return lambda system, prompt: {"choice": number, "why": why}


def test_the_profiles_links_are_in_the_bin_without_being_entered():
    ids = [item["id"] for item in materials.items()]
    assert ids == ["profile:site", "profile:repo", "profile:video:0"]
    assert all(item["enabled"] and item["use"] == ["comment", "share"] for item in materials.items())


def test_an_added_item_and_a_note_on_a_profile_item_are_kept():
    saved = materials.save({"items": [
        {"id": "profile:repo", "description": "Source and install steps", "topics": "open source, install", "enabled": False},
        {"url": "https://www.youtube.com/watch?v=zzzzzzzzzzz", "title": "Walkthrough", "description": "Ten minute tour"},
    ]})
    by_id = {item["id"]: item for item in saved}
    assert by_id["profile:repo"]["description"] == "Source and install steps"
    assert by_id["profile:repo"]["topics"] == ["open source", "install"]
    assert by_id["profile:repo"]["enabled"] is False
    added = [item for item in saved if not item["from_profile"]]
    assert [(item["kind"], item["title"]) for item in added] == [("video", "Walkthrough")]
    assert "https://www.youtube.com/watch?v=zzzzzzzzzzz" in post_guard.own_links()


@pytest.mark.parametrize("url", ["", "ftp://example.com/x", "javascript:alert(1)"])
def test_an_added_item_needs_an_http_link(url):
    with pytest.raises(materials.MaterialsError):
        materials.save({"items": [{"url": url, "title": "x"}]})


def test_the_model_picks_one_item_or_none(app):
    picked = materials.pick("How do I install this?", action="comment", platform="reddit", target_url=THREAD, llm=choose(2))
    assert picked["item"]["id"] == "profile:repo"
    for answer in (0, 9, "x", None):
        none = materials.pick("Keyboards", action="comment", platform="reddit", target_url=THREAD, llm=choose(answer))
        assert none["item"] is None


def test_a_model_that_cannot_be_asked_picks_nothing(app):
    def down(system, prompt):
        raise RuntimeError("offline")

    assert materials.pick("anything", action="comment", platform="reddit", target_url=THREAD, llm=down)["item"] is None


def test_an_item_is_not_offered_twice_in_one_community_or_past_the_daily_cap(app):
    def draft(url):
        row = SocialOutreachLog(platform="reddit", action="comment", status="drafted", draft_text="hello", target_url=url)
        db.session.add(row)
        db.session.commit()
        materials.record_use(row.id, {"item": materials.items()[1], "why": "fits"})
        return row.id

    first = draft(THREAD)
    assert json.loads(db.session.get(SocialOutreachLog, first).source_json)["material"]["id"] == "profile:repo"
    offered = [i["id"] for i in materials.candidates_for("comment", "reddit", "https://www.reddit.com/r/x/comments/zzz/t/")]
    assert "profile:repo" not in offered
    assert "profile:repo" in [i["id"] for i in materials.candidates_for("comment", "reddit", "https://www.reddit.com/r/y/comments/1/t/")]

    for n in range(materials.DAILY_ITEM_CAP - 1):
        draft(f"https://www.reddit.com/r/other{n}/comments/1/t/")
    assert "profile:repo" not in [i["id"] for i in materials.candidates_for("comment", "reddit", "https://www.reddit.com/r/y/comments/1/t/")]


def test_a_rejected_draft_frees_its_item(app):
    row = SocialOutreachLog(platform="reddit", action="comment", status="rejected", draft_text="hello", target_url=THREAD)
    db.session.add(row)
    db.session.commit()
    materials.record_use(row.id, {"item": materials.items()[1], "why": "fits"})
    assert "profile:repo" in [i["id"] for i in materials.candidates_for("comment", "reddit", THREAD)]


def test_a_switched_off_item_or_one_not_for_this_use_is_not_offered(app):
    materials.save({"items": [
        {"id": "profile:site", "enabled": False},
        {"id": "profile:repo", "use": ["share"]},
    ]})
    assert [i["id"] for i in materials.candidates_for("comment", "reddit", THREAD)] == ["profile:video:0"]
