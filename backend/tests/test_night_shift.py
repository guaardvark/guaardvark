"""Night shift rules: the window, the morning rule and the holds.

The store and the probes are replaced, so these run without a database, a
desktop session or a backend.
"""

import datetime

import pytest

from backend.services import night_shift as ns


def at(hhmm: str, day: int = 20) -> datetime.datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime.datetime(2026, 11, day, h, m)


@pytest.fixture
def shift(monkeypatch):
    """A night shift over an in-memory store with nobody at the machine."""
    box = {
        "settings": {},
        "queue": [{"id": 1}, {"id": 2}],
        "present": None,
        "other": None,
        "disk": None,
        "released": [],
    }
    monkeypatch.setattr(ns, "_get", lambda key, default=None: box["settings"].get(key, default))
    monkeypatch.setattr(ns, "_set", lambda key, value: box["settings"].__setitem__(key, value))
    monkeypatch.setattr(ns, "waiting_rows", lambda kind=None: list(box["queue"]) if kind == ns.NIGHT_SHIFT else [])
    monkeypatch.setattr(ns, "_release_due", lambda now: [])
    monkeypatch.setattr(ns, "presence", lambda now=None, away_s=ns.AWAY_S: {
        "present": box["present"] is not None, "reason": box["present"],
        "desktop_idle_s": 0.0, "desktop_source": "gnome", "chat_idle_s": None,
    })
    monkeypatch.setattr(ns, "_other_work", lambda: box["other"])
    monkeypatch.setattr(ns, "_disk_hold", lambda: box["disk"])

    def release(task_id):
        box["released"].append(task_id)
        box["queue"] = [r for r in box["queue"] if r["id"] != task_id]
        return True

    monkeypatch.setattr(ns, "release", release)
    monkeypatch.setattr("backend.services.job_handoff.sync", lambda factory: {})
    return box


@pytest.mark.parametrize("window, now, opened", [
    ("00:00-07:00", at("03:00"), at("00:00")),
    ("00:00-07:00", at("07:00"), None),
    ("22:30-06:00", at("23:00"), at("22:30")),
    ("22:30-06:00", at("05:59", day=21), at("22:30")),
    ("22:30-06:00", at("12:00"), None),
])
def test_window_opening(window, now, opened):
    assert ns.window_opening(now, window) == opened


@pytest.mark.parametrize("bad", ["7-8", "25:00-01:00", "01:00-01:00", "", None])
def test_bad_window_is_refused(bad):
    with pytest.raises(ValueError):
        ns.parse_window(bad)


def test_one_job_starts_in_the_window_in_order(shift):
    assert ns.tick(at("01:00"))["night_started"] == 1
    assert shift["released"] == [1]


def test_nothing_starts_before_the_window(shift):
    result = ns.tick(at("22:00"))
    assert result["night_started"] is None
    assert result["night"]["hold"] == "the window is closed"


@pytest.mark.parametrize("field, reason", [
    ("present", "the mouse or keyboard was used in the last 10 minutes"),
    ("other", "another job is in progress: a render"),
    ("disk", "only 1.0 GB free"),
])
def test_holds(shift, field, reason):
    shift[field] = reason
    result = ns.tick(at("01:00"))
    assert result["night_started"] is None
    assert result["night"]["hold"] == reason


def test_pause_holds(shift):
    shift["settings"][ns.PAUSED_KEY] = "true"
    assert ns.tick(at("01:00"))["night"]["hold"] == "the night shift is paused"


def test_keeps_going_past_the_end_while_nobody_is_back(shift):
    ns.tick(at("06:59"))
    assert ns.tick(at("08:30"))["night_started"] == 2


def test_stops_for_the_day_once_the_person_is_back(shift):
    ns.tick(at("06:59"))
    shift["present"] = "the mouse or keyboard was used in the last 10 minutes"
    assert ns.tick(at("08:30"))["night_started"] is None
    shift["present"] = None
    assert ns.tick(at("09:30"))["night_started"] is None
    assert shift["released"] == [1]


def test_a_person_back_inside_the_window_only_pauses_it(shift):
    shift["present"] = "the mouse or keyboard was used in the last 10 minutes"
    assert ns.tick(at("01:00"))["night_started"] is None
    shift["present"] = None
    assert ns.tick(at("02:00"))["night_started"] == 1


def test_a_job_added_in_the_morning_waits_for_tonight(shift):
    shift["queue"] = []
    ns.tick(at("06:59"))
    ns.tick(at("07:30"))
    shift["queue"] = [{"id": 9}]
    assert ns.tick(at("10:00"))["night_started"] is None
    assert ns.tick(at("00:30", day=21))["night_started"] == 9


def test_desktop_idle_reads_the_milliseconds_not_the_type_name(monkeypatch):
    replies = {"org.gnome.Mutter.IdleMonitor.GetIdletime": "(uint64 4842,)",
               "org.gnome.SessionManager.IsInhibited": "(false,)"}
    monkeypatch.setattr(ns, "_gdbus", lambda dest, path, method, *args: replies[method])
    assert ns.desktop_idle() == {"seconds": 4.842, "inhibited": False, "source": "gnome"}


def test_desktop_idle_unreadable_without_a_session_bus(monkeypatch):
    monkeypatch.setattr(ns, "_gdbus", lambda *args: None)
    assert ns.desktop_idle()["seconds"] is None


def test_the_small_install_offers_only_what_it_can_run(monkeypatch):
    from backend.services import schedulable

    monkeypatch.setenv("GUAARDVARK_INSTALL_SET", "chat")
    assert {k["id"] for k in schedulable.catalog()} == {"file", "csv", "code", "research"}
    monkeypatch.delenv("GUAARDVARK_INSTALL_SET")
    assert {"image", "video"} <= {k["id"] for k in schedulable.catalog()}


def _no_comfyui(monkeypatch):
    from backend.services import comfyui_update_service as cus
    monkeypatch.setattr(cus, "not_installed", lambda **kw: {
        "code": cus.NOT_INSTALLED_CODE, "message": cus.NOT_INSTALLED_MESSAGE,
        "installable": True, "installing": False})
    return cus


@pytest.mark.parametrize("task_type, request_body, path", [
    ("film_crew", {"name": "N", "script_text": "INT. ROOM."}, None),
    ("music_video", {}, {"mv_id": 3}),
    ("long_take", {}, {"take_id": "lt_1"}),
    ("tool_call", {"tool_name": "generate_music_video", "parameters": {"song": "a.mp3"}}, None),
])
def test_a_job_that_renders_on_comfyui_is_not_saved_on_a_machine_without_it(monkeypatch, task_type, request_body, path):
    """Refused at the Schedule button, with what the page offers the install on,
    and before a row is written: the job could only fail overnight."""
    from backend.services import job_handoff
    cus = _no_comfyui(monkeypatch)
    monkeypatch.setattr(ns, "_session", lambda: pytest.fail("no job may be saved"))
    with pytest.raises(job_handoff.NeedsComfyUI) as refused:
        ns.create_handoff_job(task_type, "proof", request_body, None, ns.NIGHT_SHIFT, path=path)
    assert str(refused.value) == cus.NOT_INSTALLED_MESSAGE
    assert refused.value.missing["code"] == cus.NOT_INSTALLED_CODE


def test_kinds_that_never_render_on_comfyui_are_not_asked(monkeypatch):
    from backend.services import job_handoff
    _no_comfyui(monkeypatch)
    assert job_handoff.comfyui_missing("infographic", {"scene": "x"}, None, None) is None
    assert job_handoff.comfyui_missing("cast_lora", {}, None, {"subject_id": "1"}) is None
    assert job_handoff.comfyui_missing("swarm", {"goal": "x"}, None, None) is None
    # A song on the default model renders in the audio plugin; MiniMax Music 3 is the ComfyUI one.
    assert job_handoff.comfyui_missing("music", {"style_prompt": "slow brass"}, None, None) is None
    assert job_handoff.comfyui_missing("tool_call", {"tool_name": "generate_file", "parameters": {}}, None, None) is None


def test_the_schedule_route_answers_a_missing_comfyui_with_the_install_code(monkeypatch):
    from flask import Flask
    from backend.api.night_shift_api import night_shift_bp
    cus = _no_comfyui(monkeypatch)
    monkeypatch.setattr(ns, "_session", lambda: pytest.fail("no job may be saved"))
    app = Flask(__name__)
    app.register_blueprint(night_shift_bp)
    resp = app.test_client().post("/api/night-shift/jobs", json={
        "type": "music_video", "request": {}, "path": {"mv_id": 3}, "when": "night_shift"})
    assert resp.status_code == 409
    error = resp.get_json()["error"]
    assert error["code"] == cus.NOT_INSTALLED_CODE and error["message"] == cus.NOT_INSTALLED_MESSAGE
    assert error["details"] == {"installable": True}
