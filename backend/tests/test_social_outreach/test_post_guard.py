"""Outreach does not answer itself, comment twice in a thread, or post a link
that is not its own (post_guard).

The decisions run against the in-memory database and the conftest profile
("Example App", example.com, github.com/example/app, handle "example"). The
page is the conftest stand-in (``page_read``); the scripts that read a real
page are not run here.
"""

from __future__ import annotations

import json
import time

import pytest

from backend.models import SocialOutreachLog, db
from backend.services.social_outreach import (
    content_agent,
    external_grader,
    kill_switch,
    post_guard,
    profile,
    transitions,
    watched_post,
)

THREAD = "https://www.reddit.com/r/x/comments/abc/t/"


@pytest.fixture(autouse=True)
def _profile(outreach_profile, web_access_on):
    """Every test has the filled profile, and web access on for posting."""


def add(status="approved", platform="reddit", action="comment", url=THREAD, thread="abc",
        text="hello", source=None):
    row = SocialOutreachLog(platform=platform, action=action, status=status, draft_text=text,
                            target_url=url, target_thread_id=thread,
                            source_json=json.dumps(source) if source else None)
    db.session.add(row)
    db.session.commit()
    return row


def fresh(row_id):
    db.session.expire_all()
    return db.session.get(SocialOutreachLog, row_id)


# ---- links and the product's name ----------------------------------------------------

@pytest.mark.parametrize("text", [
    "It is at example.com and https://www.example.com/gallery?utm_source=reddit.",
    "Repo: github.com/example/app/releases",
    "Demo: youtu.be/abcdefghijk, or https://www.youtube.com/watch?v=abcdefghijk",
    f"As said in {THREAD}c1/ above.",
    "Uses node.js and setup.py, see README.md; write to help@example.com.",
])
def test_own_links_and_the_thread_pass(text):
    assert post_guard.link_problems(text, thread_url=THREAD) == []


@pytest.mark.parametrize("text, needle", [
    ("Try exampel.com for that.", "misspelling of example.com"),
    ("Try exmple.com/gallery", "misspelling of example.com"),
    ("Repo: github.com/exampel/app", "not the repository link"),
    ("See ollama.com for the model.", "not one of this install's own links"),
    ("Demo: youtu.be/zyxwvutsrqp", "not one of this install's own links"),
    # The profile's video is abcdefghijk; the same letters in another case
    # name a different video, and the reason says which id is ours.
    ("Demo: youtu.be/ABCDEFGHIJK", "ours is abcdefghijk"),
])
def test_a_link_that_is_not_ours_is_named(text, needle):
    problems = post_guard.link_problems(text, thread_url=THREAD)
    assert len(problems) == 1 and needle in problems[0]


def test_a_near_miss_of_the_products_name_is_named(tmp_path):
    current = profile.save({
        "name": "Guaardvark", "pitch": "p", "site_url": "https://guaardvark.com",
        "repo_url": "https://github.com/guaardvark/guaardvark", "account_handle": "guaardvark",
    }, tmp_path / "named.json")
    assert post_guard.link_problems("I built Gaurdvark, see guardvark.com", current=current) == [
        "guardvark.com looks like a misspelling of guaardvark.com",
        "\"gaurdvark\" looks like a misspelling of guaardvark",
    ]
    assert post_guard.link_problems("Guaardvark's agent, Guaardvarks, an aardvark.", current=current) == []


def test_a_lower_cased_copy_of_a_video_id_is_caught(monkeypatch):
    monkeypatch.setattr(post_guard, "_pitch_links", lambda: ["youtu.be/blhToeR6mgo", "youtu.be/blhtoer6mgo"])
    assert post_guard.link_problems("Live: youtu.be/blhToeR6mgo") == []
    problems = post_guard.link_problems("Live: youtu.be/blhtoer6mgo")
    assert len(problems) == 1 and "wrong case" in problems[0] and "blhToeR6mgo" in problems[0]


def test_an_install_with_no_links_of_its_own_is_not_held_to_a_list(tmp_path, monkeypatch):
    # Its own path: the module's filled profile sits at tmp_path/profile.json.
    monkeypatch.setenv(profile.PROFILE_PATH_ENV, str(tmp_path / "fresh" / "profile.json"))
    assert profile.load().site_url == ""
    assert post_guard.link_problems("See ollama.com and https://anything.dev/x") == []


def test_the_grader_fails_a_bad_link_without_asking_a_model(monkeypatch):
    monkeypatch.setattr(external_grader, "_resolve_grader_model",
                        lambda: pytest.fail("the rubric must not be asked"))
    ext = external_grader.grade_draft_externally("Nice. It is at exampel.com", "TITLE: t", target_url=THREAD)
    assert ext["checked"] is True and ext["passed"] is False
    assert ext[external_grader.LINKS_QUESTION] == 0
    assert "misspelling of example.com" in ext["reason"]


def test_a_clean_draft_goes_on_to_the_rubric(monkeypatch):
    monkeypatch.setattr(external_grader, "_resolve_grader_model", lambda: None)
    ext = external_grader.grade_draft_externally("Nice. It is at example.com", "TITLE: t", target_url=THREAD)
    assert ext["checked"] is False and ext["reason"] == "no_grader_model_loaded"


# ---- what the log knows ----------------------------------------------------------------

def test_a_thread_we_posted_in_is_refused_unless_a_person_asks(app):
    add(status="posted")
    refusal = post_guard.record_refusal("reddit", "comment", THREAD, "abc")
    assert refusal.code == post_guard.ALREADY_REPLIED
    assert post_guard.record_refusal("reddit", "comment", THREAD.replace("www.", "old."), None).code == post_guard.ALREADY_REPLIED
    assert post_guard.record_refusal("reddit", "comment", THREAD, "abc", follow_up=True) is None
    assert post_guard.record_refusal("reddit", "comment", "https://www.reddit.com/r/x/comments/zzz/t/", "zzz") is None


@pytest.mark.parametrize("status, reason, counts", [
    ("submitting", "submitting_since:2026-01-01T00:00:00+00:00", True),
    ("aborted", "servo: submitted_unconfirmed: may be live", True),
    ("aborted", "servo: typed_text_mismatch", False),
    ("approved", None, False),
    ("rejected", None, False),
])
def test_only_rows_that_are_or_may_be_live_count(app, status, reason, counts):
    row = add(status=status)
    row.abort_reason = reason
    db.session.commit()
    assert (post_guard.record_refusal("reddit", "comment", THREAD, "abc") is not None) is counts


def test_our_own_post_and_our_own_author_are_refused(app):
    add(status="posted", action="share", url="https://www.reddit.com/r/x", thread="own1")
    assert post_guard.record_refusal("reddit", "comment", "https://www.reddit.com/r/x/comments/own1/t/", "own1").code == post_guard.OWN_CONTENT
    assert post_guard.record_refusal("reddit", "comment", THREAD, "abc", author="u/Example").code == post_guard.OWN_CONTENT
    assert post_guard.record_refusal("reddit", "comment", THREAD, "abc", author="someone") is None


@pytest.mark.parametrize("action", ["comment", "share", "post"])
@pytest.mark.parametrize("url", [
    "https://www.reddit.com/r/ExampleApp",
    "https://old.reddit.com/r/exampleapp/comments/abc/t/",
    "https://www.reddit.com/r/example/comments/abc/t/",
])
def test_nothing_is_drafted_for_the_projects_own_community(app, action, url):
    refusal = post_guard.record_refusal("reddit", action, url, "abc", author="someone")
    assert refusal.code == post_guard.OWN_COMMUNITY


def test_another_community_is_not_the_projects_own(app):
    assert post_guard.community_refusal("reddit", "https://www.reddit.com/r/examples/comments/abc/t/") is None
    assert post_guard.community_refusal("reddit", "https://example.com/r/ExampleApp") is None
    assert post_guard.community_refusal("youtube", "https://www.reddit.com/r/ExampleApp") is None


def test_an_approved_share_to_the_own_community_is_closed_not_posted(app):
    row = add(action="share", url="https://www.reddit.com/r/ExampleApp", thread=None,
              text=json.dumps({"title": "hello", "link_url": "https://example.com"}))
    assert "own community" in post_guard.turn_away(row)
    assert fresh(row.id).status == "aborted"


def test_a_share_or_post_of_our_own_answers_nothing(app):
    add(status="posted", action="share", url="https://www.reddit.com/r/x", thread=None)
    assert post_guard.record_refusal("reddit", "share", "https://www.reddit.com/r/x", None) is None


def test_the_content_agent_writes_nothing_for_our_own_post(app, monkeypatch):
    from backend.services.social_outreach import persona

    monkeypatch.setattr(persona, "draft_outreach_text", lambda **k: pytest.fail("nothing should be drafted"))
    row = add(status="candidate", text=json.dumps({"title": "t", "author": "example", "feature_hint": "rag"}))
    result = content_agent.ContentAgent().draft_candidate(row.id)
    assert result["reason"] == post_guard.OWN_CONTENT
    assert fresh(row.id).status == "rejected"
    assert fresh(row.id).abort_reason.startswith("own_content:")


# ---- what the page says ----------------------------------------------------------------

PAGE = {"me": "example_reddit", "post_author": "stranger",
        "box": {"focused": True, "in_comment": False, "parent_author": ""}, "authors": ["a", "b"]}


def judge(page, action="comment", platform="reddit", **kw):
    refusal = post_guard.judge_page(platform, action, page, names={"example"}, **kw)
    return refusal.code if refusal else None


def test_a_strangers_post_without_our_comment_may_be_submitted():
    assert judge(PAGE) is None


@pytest.mark.parametrize("change, code", [
    ({"post_author": "Example_Reddit"}, post_guard.OWN_CONTENT),
    ({"post_author": "u/example"}, post_guard.OWN_CONTENT),
    ({"box": {"focused": True, "in_comment": True, "parent_author": "example_reddit"}}, post_guard.OWN_CONTENT),
    ({"authors": ["a", "example_reddit"]}, post_guard.ALREADY_REPLIED),
    ({"post_author": ""}, post_guard.AUTHOR_UNREADABLE),
    ({"me": ""}, post_guard.AUTHOR_UNREADABLE),
    ({"box": {"focused": False, "in_comment": False, "parent_author": ""}}, post_guard.AUTHOR_UNREADABLE),
    ({"box": {"focused": True, "in_comment": True, "parent_author": ""}}, post_guard.AUTHOR_UNREADABLE),
])
def test_our_own_or_unreadable_stops_the_submit(change, code):
    assert judge({**PAGE, **change}) == code


def test_a_page_that_cannot_be_read_stops_the_submit():
    assert judge(None, why_unread="connect failed") == post_guard.AUTHOR_UNREADABLE


def test_a_follow_up_passes_our_comment_but_never_our_own_post():
    ours = {**PAGE, "authors": ["example_reddit"]}
    assert judge(ours, follow_up=True) is None
    assert judge({**ours, "post_author": "example_reddit"}, follow_up=True) == post_guard.OWN_CONTENT


@pytest.mark.parametrize("thread, code", [
    ({"authors": ["@example", "@viewer"], "hidden": False}, None),
    ({"authors": ["@viewer"], "hidden": False}, None),
    ({"authors": ["@viewer", "@example"], "hidden": False}, post_guard.OWN_CONTENT),
    ({"authors": ["@example"], "hidden": False}, post_guard.OWN_CONTENT),
    ({"authors": ["@viewer"], "hidden": True}, post_guard.AUTHOR_UNREADABLE),
    ({"authors": [], "hidden": False}, post_guard.AUTHOR_UNREADABLE),
])
def test_a_youtube_reply_answers_the_threads_newest_comment(thread, code):
    page = {"me": "", "post_author": "@example", "authors": ["@example", "@viewer"],
            "box": {"focused": True, "in_comment": True, "parent_author": "@example"}, "thread": thread}
    assert judge(page, action="reply", platform="youtube") == code


# ---- an approved draft at the moment it would post ---------------------------------------

@pytest.fixture
def posting(app, monkeypatch, fake_redis, watching):
    monkeypatch.setattr(kill_switch, "is_enabled", lambda: True)
    monkeypatch.setattr(kill_switch, "cadence_allows_post", lambda platform: (True, None))
    published: list[str] = []

    def poster(url, text, before_submit=None, **kwargs):
        if before_submit is not None and not before_submit():
            return False, transitions.WITHDRAWN_BEFORE_SUBMIT
        published.append(url)
        return True, "ok"

    monkeypatch.setattr("backend.services.social_outreach.reddit_outreach.post_comment_via_servo", poster)
    monkeypatch.setattr("backend.services.social_outreach.reddit_outreach.record_post_via_backend",
                        lambda audit_id, *a, **k: transitions.mark_posted(audit_id, "hello"))
    return published


def test_an_approved_draft_with_a_misspelled_domain_is_closed_not_posted(posting):
    row = add(text="Cool project. More at exampel.com/gallery")
    posted, message = watched_post._run(row.id, time.time())
    assert not posted and "misspelling of example.com" in message
    assert posting == []
    assert fresh(row.id).status == "aborted"
    assert fresh(row.id).abort_reason.startswith("link_check_failed:")


def test_the_click_refuses_it_too(posting):
    row = add(text="Cool project. More at exampel.com/gallery")
    outcome = watched_post.start(row.id, dispatch=lambda *a: pytest.fail("must not be queued"))
    assert not outcome.started and outcome.status == "aborted"


def test_a_second_comment_in_a_thread_waits_for_a_person_to_ask(posting):
    add(status="posted")
    row = add()
    posted, message = watched_post._run(row.id, time.time())
    assert not posted and "already commented" in message
    assert fresh(row.id).status == "approved" and posting == []

    assert post_guard.allow_follow_up(row.id)
    posted, _message = watched_post._run(row.id, time.time())
    assert posted and posting == [THREAD]


def test_our_comment_on_the_page_aborts_at_the_submit_step(posting, page_read):
    page_read["page"] = {**page_read["page"], "authors": ["a_stranger", "example"]}
    row = add()
    posted, message = watched_post._run(row.id, time.time())
    assert not posted and posting == [] and page_read["reads"] == 1
    assert fresh(row.id).status == "aborted"
    assert fresh(row.id).abort_reason.startswith("already_replied_in_thread:")


def test_our_own_post_on_the_page_aborts_at_the_submit_step(posting, page_read):
    page_read["page"] = {**page_read["page"], "post_author": "example"}
    row = add()
    posted, _message = watched_post._run(row.id, time.time())
    assert not posted and posting == []
    assert fresh(row.id).abort_reason.startswith("own_content:")


def test_an_unreadable_page_aborts_at_the_submit_step(posting, page_read):
    page_read["page"] = None
    row = add()
    posted, _message = watched_post._run(row.id, time.time())
    assert not posted and posting == []
    assert fresh(row.id).status == "aborted"
    assert fresh(row.id).abort_reason.startswith("author_unreadable:")


def test_a_clean_draft_on_a_strangers_thread_posts(posting, page_read):
    row = add(text="Nice work. I built this too: github.com/example/app")
    posted, _message = watched_post._run(row.id, time.time())
    assert posted and posting == [THREAD] and page_read["reads"] == 1
    assert fresh(row.id).status == "posted"


def test_a_lookalike_host_is_not_read_as_youtube():
    from backend.services.social_outreach.post_guard import _video_id

    assert _video_id("https://www.youtube.com/watch?v=abcdefghijk") == "abcdefghijk"
    assert _video_id("https://music.youtube.com/watch?v=abcdefghijk") == "abcdefghijk"
    assert _video_id("https://notyoutube.com/watch?v=abcdefghijk") == ""
