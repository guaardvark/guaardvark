#!/usr/bin/env python3
"""The record a lesson is distilled from, and the hand actions that feed it."""

import os
import sys
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
os.environ["GUAARDVARK_MODE"] = "test"

try:
    from flask import Flask
    from backend.models import db, ToolFeedback, LLMMessage
    from backend.services import lesson_transcript
    from backend.services import lesson_hand_actions as hand
except Exception:
    pytest.skip("Flask or backend modules not available", allow_module_level=True)


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:"})
    db.init_app(app)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


T0 = datetime(2026, 11, 28, 23, 30, 0)


def _msg(role, content, seconds, extra=None, session="s"):
    row = LLMMessage(session_id=session, role=role, content=content,
                     extra_data=extra, timestamp=T0 + timedelta(seconds=seconds))
    db.session.add(row)
    db.session.flush()
    return row


def _thumb(row, positive=True, lesson="L", why=None):
    db.session.add(ToolFeedback(
        session_id=row.session_id, lesson_id=lesson, tool_name="response",
        task=row.content[:200], positive=positive, verdict="up" if positive else "down",
        message_id=row.id, kind="response", why_text=why,
        created_at=row.timestamp + timedelta(seconds=5)))


def test_a_turn_carries_the_request_the_actions_and_the_verdict(app):
    _msg("user", "Click the Pages menu item", 0)
    reply = _msg("assistant", "I clicked the Pages menu item.", 10, extra={"agentThinkingSteps": [
        {"iteration": 1, "label": "click — Pages menu item", "reasoning": "r",
         "outcome": "clicked at (120, 340): the screen changed"},
        {"iteration": 2, "label": "done", "reasoning": "r"},
    ]})
    _thumb(reply)
    db.session.commit()

    entries = lesson_transcript.build_entries("L", "s", started_at=T0 - timedelta(seconds=1))

    assert entries == [{
        "kind": "turn", "said": "Click the Pages menu item",
        "actions": ["click — Pages menu item -> clicked: the screen changed", "done"],
        "reply": "I clicked the Pages menu item.", "verdict": "up", "why": "",
    }]
    text = lesson_transcript.render(entries)
    assert '1. [APPROVED WITH A THUMBS-UP] USER SAID: "Click the Pages menu item"' in text
    assert "(120" not in text


def test_typed_corrections_and_unthumbed_turns_are_in_the_record(app):
    _msg("user", "Open the menu", 0)
    wrong = _msg("assistant", "I clicked the Performance menu item.", 10)
    _thumb(wrong)
    _msg("user", "I did not ask you to click the performance menu item. Click Pages.", 20)
    _msg("assistant", "I clicked Pages.", 30)
    _msg("user", "next time, remember the down arrow key", 40)
    db.session.commit()

    entries = lesson_transcript.build_entries("L", "s", started_at=T0 - timedelta(seconds=1))

    assert [e["kind"] for e in entries] == ["turn", "turn", "said"]
    assert entries[1]["said"].startswith("I did not ask you")
    assert entries[1]["verdict"] is None
    assert entries[2]["text"] == "next time, remember the down arrow key"
    text = lesson_transcript.render(entries)
    # The objection sits under the approved turn it answers.
    assert 'USER\'S NEXT MESSAGE: "I did not ask you to click the performance menu item.' in text
    assert '2. [NO VERDICT, NOT A STEP] USER SAID: "I did not ask you' in text


def test_hand_actions_sit_where_they_happened(app):
    _msg("user", "scroll down a bit", 0)
    _msg("assistant", "The scroll attempts failed.", 20)
    db.session.add(ToolFeedback(
        session_id="s", lesson_id="L", tool_name=hand.PEARL_TOOL_NAME, positive=True, verdict="up",
        task="Scroll down over the report table", kind=f"{hand.PEARL_KIND_PREFIX}1:1",
        created_at=T0 + timedelta(seconds=30)))
    _msg("user", "I scrolled down for you", 40)
    db.session.commit()

    entries = lesson_transcript.build_entries("L", "s", started_at=T0 - timedelta(seconds=1))

    assert [e["kind"] for e in entries] == ["turn", "hand", "said"]
    assert lesson_transcript.teachable(entries)
    assert "2. [STEP, DONE BY THE USER THEMSELVES on the screen] Scroll down over the report table" in \
        lesson_transcript.render(entries)


def test_without_a_start_time_the_record_begins_at_the_first_thumbed_request(app):
    _msg("user", "something from before the lesson", -600)
    _msg("assistant", "an old reply", -590)
    _msg("user", "Open firefox", 0)
    reply = _msg("assistant", "Firefox is open.", 10)
    _thumb(reply)
    db.session.commit()

    entries = lesson_transcript.build_entries("L", "s")

    assert [e["said"] for e in entries] == ["Open firefox"]


def test_nothing_teachable_without_a_thumbs_up_or_a_hand_action(app):
    _msg("user", "do a thing", 0)
    reply = _msg("assistant", "done", 10)
    _thumb(reply, positive=False, why="wrong button")
    db.session.commit()

    entries = lesson_transcript.build_entries("L", "s", started_at=T0 - timedelta(seconds=1))

    assert not lesson_transcript.teachable(entries)
    assert lesson_transcript.fallback_steps(entries) == [{"order": 1, "text": "Avoid: wrong button"}]


def test_fallback_steps_use_the_request_not_the_reply(app):
    entries = [
        {"kind": "turn", "said": "Open firefox", "actions": [], "reply": "I clicked the icon.",
         "verdict": "up", "why": ""},
        {"kind": "hand", "text": "Scroll down"},
        {"kind": "turn", "said": "x", "actions": [], "reply": "y", "verdict": None, "why": ""},
    ]
    assert [s["text"] for s in lesson_transcript.fallback_steps(entries)] == ["Open firefox", "Scroll down"]


def test_steps_built_on_an_unconfirmed_turn_are_dropped():
    entries = [
        {"kind": "turn", "said": "Open firefox", "actions": [], "reply": "", "verdict": "up", "why": ""},
        {"kind": "turn", "said": "press down once", "actions": [], "reply": "", "verdict": None, "why": ""},
        {"kind": "said", "text": "next time use the wheel"},
    ]
    steps = [
        {"order": 1, "from": 1, "text": "Open {browser}"},
        {"order": 2, "from": 2, "text": "Press the down arrow key once"},
        {"order": 3, "from": 2, "text": "Avoid: pressing it three times", "kind": "avoid"},
        {"order": 4, "from": 3, "text": "Remember: the wheel also scrolls", "kind": "remember"},
        {"order": 5, "text": "A step that names no line"},
        {"order": 6, "from": "nine", "text": "A step with a bad line"},
    ]
    kept = lesson_transcript.drop_unconfirmed(steps, entries)
    assert [s["order"] for s in kept] == [1, 3, 4, 5, 6]


class TestHandActions:
    def _recorder(self):
        rec = hand._Recorder()
        rec.saved = []
        rec._save = rec.saved.append
        return rec

    LESSON = {"id": "L", "session_id": "s"}

    def test_press_and_release_in_place_is_a_click(self):
        rec = self._recorder()
        rec.observe(None, self.LESSON, "down", x=100, y=100, button="left")
        rec.observe(None, self.LESSON, "up", x=102, y=101, button="left")
        assert rec.flush(timeout=5)
        assert [e["type"] for e in rec.saved] == ["click"]

    def test_a_release_elsewhere_is_a_drag(self):
        rec = self._recorder()
        rec.observe(None, self.LESSON, "down", x=100, y=100, button="left")
        rec.observe(None, self.LESSON, "up", x=300, y=110, button="left")
        assert rec.flush(timeout=5)
        assert hand.describe_action(rec.saved[0], "the slider handle") == "Drag the slider handle right"

    def test_bursts_fold_into_one_action_each(self):
        rec = self._recorder()
        for _ in range(3):
            rec.observe(None, self.LESSON, "scroll", x=500, y=600, amount=-3)
        rec.observe(None, self.LESSON, "type", text="hel")
        rec.observe(None, self.LESSON, "type", text="lo")
        for _ in range(2):
            rec.observe(None, self.LESSON, "hotkey", keys="Down")
        rec.observe(None, self.LESSON, "hotkey", keys="Return")
        assert rec.flush(timeout=5)
        assert [hand.describe_action(e) for e in rec.saved] == [
            "Scroll down", 'Type "hello"', "Press Down arrow 2 times", "Press Enter"]

    def test_a_frame_is_wanted_only_where_a_target_is_described(self):
        rec = self._recorder()
        assert rec.wants_frame("click") and rec.wants_frame("down") and rec.wants_frame("scroll")
        assert not rec.wants_frame("type") and not rec.wants_frame("hotkey")
        rec.observe(None, self.LESSON, "scroll", x=1, y=1, amount=-3)
        assert not rec.wants_frame("scroll")
        rec.flush(timeout=5)
