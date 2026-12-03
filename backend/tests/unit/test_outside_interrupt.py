"""A render ComfyUI stopped is a cancel only when this install asked for it, and
the night shift puts an outside interrupt back in line once."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.services import interrupt_requests as ir
from backend.services import job_handoff
from backend.services.comfyui_video_generator import ComfyUIVideoGenerator
from backend.services.job_types import RENDER_ERROR_POLICY, RenderErrorKind, RenderFailure, describe_failure


@pytest.fixture(autouse=True)
def notes_in_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(ir, "_path", lambda: tmp_path / ir.FILE_NAME)


def test_a_noted_prompt_is_a_requested_interrupt():
    assert ir.requested("p1") is False
    ir.note("p1", reason="cancel")
    assert ir.requested("p1") is True
    assert ir.requested("p2") is False


def test_an_unscoped_note_explains_only_what_ends_soon_after():
    ir.note(None, reason="cancel, nothing tracked")
    assert ir.requested("anything") is True
    assert ir.requested("anything", now=__import__("time").time() + ir.UNSCOPED_WINDOW_S + 5) is False


def test_old_notes_stop_counting():
    ir.note("p1")
    assert ir.requested("p1", now=__import__("time").time() + ir.KEEP_S + 5) is False


def test_an_unexplained_interrupt_is_reported_as_outside():
    cancelled = RenderFailure(RenderErrorKind.CANCELLED, "ComfyUI interrupted the render")
    outside = ComfyUIVideoGenerator._interrupt_origin("p-unknown", cancelled)
    assert outside.kind == RenderErrorKind.INTERRUPTED
    assert "not cancelled here" in str(outside)

    ir.note("p-asked")
    assert ComfyUIVideoGenerator._interrupt_origin("p-asked", cancelled) is cancelled

    oom = RenderFailure(RenderErrorKind.OOM, "out of memory")
    assert ComfyUIVideoGenerator._interrupt_origin("p-unknown", oom) is oom
    assert ComfyUIVideoGenerator._interrupt_origin("p-unknown", None) is None


def test_the_new_kind_has_a_policy_and_is_not_retried_by_the_batch():
    assert RENDER_ERROR_POLICY[RenderErrorKind.INTERRUPTED]["retryable"] is False
    record = describe_failure(RenderErrorKind.INTERRUPTED, "stopped")
    assert record["kind"] == "interrupted" and record["label"] == "Stopped from outside"


def test_the_status_reader_carries_the_failure_kind():
    kind = job_handoff.HANDOFFS["video_batch"]
    state = job_handoff._read_fields(kind, {
        "status": "error", "total_videos": 1, "completed_videos": 0, "failed_videos": 1,
        "failure": {"kind": "interrupted", "message": "stopped"}})
    assert state["ended"] == "failed" and state["failure_kind"] == "interrupted"


class _Session:
    def __init__(self, rowcount):
        self.rowcount = rowcount
        self.sql = []

    def execute(self, statement, params=None):
        self.sql.append((str(statement), dict(params or {})))
        return SimpleNamespace(rowcount=self.rowcount)


def test_requeue_is_one_guarded_update_for_night_shift_rows_not_yet_retried():
    s = _Session(rowcount=1)
    assert job_handoff._requeue_interrupted(s, 156, "Video batch VideoBatch_X", "utc") is True
    sql, params = s.sql[0]
    assert "status = 'waiting'" in sql and "handler_config = NULL" in sql
    assert "schedule_type = 'night_shift'" in sql
    assert "COALESCE(retry_count, 0) < :limit" in sql and params["limit"] == 1
    assert "retry_count = COALESCE(retry_count, 0) + 1" in sql

    assert job_handoff._requeue_interrupted(_Session(rowcount=0), 156, "x", "utc") is False


def test_the_retry_is_off_unless_the_setting_is_on(monkeypatch):
    import backend.utils.settings_utils as su
    monkeypatch.setattr(su, "get_setting", lambda key, default=None, cast=str: default)
    assert job_handoff._retry_interrupted_enabled() is False
    monkeypatch.setattr(su, "get_setting", lambda key, default=None, cast=str: "true")
    assert job_handoff._retry_interrupted_enabled() is True


def test_every_scoped_stop_is_noted_before_it_is_sent(monkeypatch):
    from backend.services import comfyui_prompt_owner as owner

    sent = []

    def post(url, json=None, timeout=0):
        # The note is on file before ComfyUI hears of the stop.
        sent.append((url.rsplit("/", 1)[-1], ir.requested("p-ours")))

    monkeypatch.setattr(owner.requests, "post", post)
    assert owner.stop_prompts("http://comfy.test", ["p-ours"]) == ["p-ours"]
    assert sent == [("queue", True), ("interrupt", True)]
    assert ir.requested("p-someone-else") is False
