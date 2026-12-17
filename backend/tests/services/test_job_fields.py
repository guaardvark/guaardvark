"""Job settings as form fields, free file names and the upscale history."""

import pytest

from backend.services import job_fields, output_names


def _spec(name, type_, default=None):
    return {"name": name, "type": type_, "required": False, "default": default, "description": ""}


def test_with_values_marks_what_the_job_left_to_its_default():
    rows = job_fields.with_values([_spec("row_count", "int", 10), _spec("filename", "string")], {"filename": "tea.csv"})
    assert [(r["name"], r["value"], r["is_set"]) for r in rows] == [
        ("row_count", 10, False), ("filename", "tea.csv", True)]


def test_with_values_shows_saved_keys_nothing_declares():
    rows = job_fields.with_values([], {"steps": 4, "adapters": [{"id": "a"}], "ui_config": {"x": 1}, "wait_for_result": False})
    assert [(r["name"], r["type"]) for r in rows] == [("steps", "int"), ("adapters", "json")]


def test_a_value_its_declared_type_would_lose_keeps_its_own():
    row, = job_fields.with_values([_spec("shapes", "string")], {"shapes": ["wide", "tall"]})
    assert row["type"] == "list"


@pytest.mark.parametrize("value, kind", [
    ([3, 4], "list"), (["a", "b"], "list"), (["a\nb"], "json"), ({"a": 1}, "json"), (True, "bool"), (1.5, "float"),
])
def test_type_of(value, kind):
    assert job_fields.type_of("x", value) == kind


def test_free_name_numbers_a_name_in_use(tmp_path):
    assert output_names.free_name(str(tmp_path), "tea.csv") == "tea.csv"
    (tmp_path / "tea.csv").write_text("")
    assert output_names.free_name(str(tmp_path), "tea.csv") == "tea-2.csv"
    assert output_names.free_name(str(tmp_path), "tea.csv", {"tea-2.csv"}) == "tea-3.csv"
    (tmp_path / "tea-2.csv").write_text("")
    assert output_names.free_name(str(tmp_path), "tea-2.csv") == "tea-3.csv"


def test_upscale_history_survives_a_restart(tmp_path, monkeypatch):
    from backend import config
    from backend.services import upscale_supervisor as us

    monkeypatch.setattr(config, "STORAGE_DIR", str(tmp_path))
    first = us.UpscaleSupervisor()
    for job_id, status in (("up_a", "completed"), ("up_b", "running")):
        first._jobs[job_id] = us.UpscaleJob(
            id=job_id, kind="video", path="/upscale/video", payload={"input_path": "/v.mp4", "scale": 2}, model="m",
            vram_mb=1, label="v.mp4", status=status)
    first._save()

    again = us.UpscaleSupervisor()
    assert again.request_of("up_a") == ("video", {"input_path": "/v.mp4", "scale": 2})
    assert again.get_job("up_a")["status"] == "completed"
    assert again.get_job("up_b")["status"] == "failed"
    assert "restarted" in again.get_job("up_b")["error"]
