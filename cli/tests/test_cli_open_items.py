"""Regression tests for CLI fixes: cancel routing and errors, undo safety,
server choice, per-command timeouts, JSON envelopes, /edit guard, launch
ports, /cd-relative paths and the audio sfx response."""

import json

from typer.testing import CliRunner

from llx.client import LlxError
from llx.main import app


runner = CliRunner()


# ---- jobs cancel -----------------------------------------------------------

def test_cancel_route_id_maps_bare_batch_and_task_ids():
    from llx.commands.jobs import cancel_route_id

    assert cancel_route_id("training:4") == "training:4"
    assert cancel_route_id("ImageBatch_12-07-2026_001") == "image_batch:ImageBatch_12-07-2026_001"
    assert cancel_route_id("VideoBatch_12-07-2026_001") == "video_gen:VideoBatch_12-07-2026_001"
    assert cancel_route_id("42") == "task:42"
    assert cancel_route_id("index_doc_17") is None


class _CancelClient:
    server_url = "http://localhost:5002"

    def __init__(self):
        self.posted = []

    def post(self, endpoint, json=None, **kwargs):
        self.posted.append(endpoint)
        if endpoint.startswith("/api/jobs/"):
            return {"id": endpoint.split("/")[3], "cancelled": False, "reason": "Cancel transport refused"}
        raise LlxError("No running job with id nope.", 404, data={"cancelled": False})


def test_cancel_unknown_bare_id_fails(monkeypatch):
    fake = _CancelClient()
    monkeypatch.setattr("llx.commands.jobs.get_client", lambda server=None: fake)
    result = runner.invoke(app, ["jobs", "cancel", "nope", "--json"])
    assert result.exit_code != 0
    assert fake.posted == ["/api/meta/cancel_job/nope"]
    assert "success" not in result.stdout


def test_cancel_refused_batch_fails_with_json_error(monkeypatch):
    fake = _CancelClient()
    monkeypatch.setattr("llx.commands.jobs.get_client", lambda server=None: fake)
    result = runner.invoke(app, ["jobs", "cancel", "ImageBatch_x", "--json"])
    assert result.exit_code == 1
    assert fake.posted == ["/api/jobs/image_batch:ImageBatch_x/cancel"]
    assert json.loads(result.stdout)["error"]["code"] == "CANCEL_FAILED"


# ---- /undo -----------------------------------------------------------------

def test_undo_backs_up_current_text_and_can_be_undone(tmp_path):
    from llx.local_tools import apply_search_replace, list_backups, undo_edit

    f = tmp_path / "a.txt"
    f.write_text("one\n", encoding="utf-8")
    assert apply_search_replace("a.txt", "one", "two", cwd=tmp_path)["success"]
    assert apply_search_replace("a.txt", "two", "three", cwd=tmp_path)["success"]
    # Two edits in the same second keep separate backups.
    assert len(list_backups(f)) == 2

    first = undo_edit("a.txt", cwd=tmp_path)
    assert first["success"] and f.read_text(encoding="utf-8") == "two\n"
    assert first["backup"] and (tmp_path / first["backup"]).read_text(encoding="utf-8") == "three\n"

    again = undo_edit("a.txt", cwd=tmp_path)
    assert again["success"] and f.read_text(encoding="utf-8") == "three\n"


def test_undo_without_backup_fails(tmp_path):
    from llx.local_tools import undo_edit

    (tmp_path / "b.txt").write_text("x", encoding="utf-8")
    res = undo_edit("b.txt", cwd=tmp_path)
    assert res["success"] is False and "backup" in res["error"]


# ---- /edit guard -----------------------------------------------------------

def test_edit_guard_allows_other_projects_config_py(tmp_path):
    from llx.local_tools import _is_protected

    assert _is_protected(tmp_path / "myapp" / "config.py") == (False, None)
    assert _is_protected(tmp_path / "backend" / "config.py")[0] is True
    assert _is_protected(tmp_path / "start.sh")[0] is True


# ---- /cd-relative paths ----------------------------------------------------

def test_mentions_resolve_against_given_cwd(tmp_path):
    from llx.utils import parse_file_mentions_with_metadata

    (tmp_path / "notes.txt").write_text("hello from cwd", encoding="utf-8")
    text, attachments = parse_file_mentions_with_metadata("look at @notes.txt", cwd=tmp_path)
    assert "hello from cwd" in text
    assert attachments[0]["path"] == str(tmp_path / "notes.txt")


def test_path_completion_uses_repl_cwd(tmp_path):
    from prompt_toolkit.document import Document
    from llx.completer import SlashCompleter

    (tmp_path / "zz_only_here.py").write_text("", encoding="utf-8")
    completer = SlashCompleter(get_cwd=lambda: tmp_path)
    names = [c.text for c in completer.get_completions(Document("/read zz_"), None)]
    assert "zz_only_here.py" in names


# ---- saved server ----------------------------------------------------------

def _saved(monkeypatch, tmp_path, url):
    import llx.config as c

    cfg = tmp_path / "cli.json"
    cfg.write_text(json.dumps({"server": url}), encoding="utf-8")
    monkeypatch.setattr(c, "CONFIG_FILE", cfg)
    monkeypatch.setattr(c, "LEGACY_CONFIG_FILE", tmp_path / "absent.json")
    monkeypatch.delenv(c.ENV_SERVER, raising=False)
    monkeypatch.delenv(c.ENV_SERVER_ALT, raising=False)
    return c


def test_saved_remote_server_wins_over_discovery(monkeypatch, tmp_path):
    c = _saved(monkeypatch, tmp_path, "http://studio.lan:5000")
    monkeypatch.setattr(c, "_discover_runtime_server", lambda: "http://localhost:5000")
    url, source = c.resolve_server_url()
    assert url == "http://studio.lan:5000" and source.startswith("saved")
    assert c.server_choice_note() is None


def test_passed_over_local_server_is_named(monkeypatch, tmp_path):
    c = _saved(monkeypatch, tmp_path, "http://127.0.0.1:5999")
    monkeypatch.setattr(c, "_discover_runtime_server", lambda: "http://localhost:5000")
    assert c.resolve_server_url()[0] == "http://localhost:5000"
    note = c.server_choice_note()
    assert "http://localhost:5000" in note and "http://127.0.0.1:5999" in note


def test_no_note_when_saved_server_is_the_one_found(monkeypatch, tmp_path):
    c = _saved(monkeypatch, tmp_path, "http://127.0.0.1:5000/")
    monkeypatch.setattr(c, "_discover_runtime_server", lambda: "http://localhost:5000")
    assert c.server_choice_note() is None


# ---- long request timeouts -------------------------------------------------

def test_long_timeout_rises_above_default_and_yields_to_explicit(monkeypatch):
    import llx.client as client_mod

    monkeypatch.setattr(client_mod, "get_global_timeout", lambda: None)
    monkeypatch.setattr(client_mod, "resolve_timeout", lambda: (60.0, "default"))
    assert client_mod.long_request_timeout("backup") == client_mod.LONG_REQUEST_SECONDS["backup"]
    monkeypatch.setattr(client_mod, "resolve_timeout", lambda: (7200.0, "saved file (x)"))
    assert client_mod.long_request_timeout("backup") == 7200.0
    monkeypatch.setattr(client_mod, "resolve_timeout", lambda: (30.0, "env GUAARDVARK_TIMEOUT"))
    assert client_mod.long_request_timeout("agent_run") == 30.0
    monkeypatch.setattr(client_mod, "get_global_timeout", lambda: 5.0)
    assert client_mod.long_request_timeout("generate_csv") == 5.0


def test_backup_create_sends_long_timeout(monkeypatch):
    sent = {}

    class _Client:
        def post(self, path, json=None, **kwargs):
            sent.update(kwargs)
            return {"file": "b.zip"}

    monkeypatch.setattr("llx.commands.backup.get_client", lambda server=None: _Client())
    monkeypatch.setattr("llx.commands.backup.long_request_timeout", lambda kind: 1234.0)
    result = runner.invoke(app, ["backup", "create", "--json"])
    assert result.exit_code == 0
    assert sent["timeout"] == 1234.0


# ---- JSON envelopes --------------------------------------------------------

class _DeleteClient:
    server_url = "http://localhost:5002"

    def __init__(self):
        self.deleted = []

    def get(self, endpoint, **params):
        if endpoint == "/api/production":
            return {"data": {"productions": [{"id": 3, "name": "Short", "current_stage": "script"}]}}
        if endpoint.startswith("/api/production/"):
            return {"data": {"id": 3, "name": "Short", "shots": []}}
        return {}

    def delete(self, path):
        self.deleted.append(path)
        return {}


def test_film_crew_list_and_status_are_wrapped(monkeypatch):
    monkeypatch.setattr("llx.commands.film_crew.get_client", lambda server=None: _DeleteClient())
    listed = json.loads(runner.invoke(app, ["film-crew", "list", "--json"]).stdout)
    assert listed["status"] == "success" and listed["data"]["productions"][0]["id"] == 3
    status = json.loads(runner.invoke(app, ["film-crew", "status", "3", "--json"]).stdout)
    assert status == {"status": "success", "data": {"id": 3, "name": "Short", "shots": []}}


def test_logs_stats_and_search_are_wrapped(monkeypatch, tmp_path):
    (tmp_path / "backend.log").write_text("ok\nERROR boom\n", encoding="utf-8")
    monkeypatch.setattr("llx.commands.logs._log_dir", lambda: str(tmp_path))
    monkeypatch.setattr("llx.commands.logs.SERVICE_LOGS", {"backend": "backend.log"})
    stats = json.loads(runner.invoke(app, ["logs", "stats", "--json"]).stdout)
    assert stats["status"] == "success" and stats["data"]["services"]["backend"]["errors"] == 1
    found = json.loads(runner.invoke(app, ["logs", "search", "boom", "--json"]).stdout)
    assert found["status"] == "success" and found["data"]["matches"][0]["line_number"] == 2


def test_delete_commands_take_json(monkeypatch):
    fake = _DeleteClient()
    for module in ("projects", "videos", "music_video", "film_crew", "backup"):
        monkeypatch.setattr(f"llx.commands.{module}.get_client", lambda server=None: fake)
    cases = [
        (["projects", "delete", "7"], {"id": 7, "deleted": True}),
        (["videos", "delete", "VideoBatch_x"], {"batch_id": "VideoBatch_x", "deleted": True}),
        (["music-video", "delete", "8"], {"id": 8, "deleted": True}),
        (["film-crew", "delete", "9"], {"id": 9, "deleted": True}),
        (["backup", "delete", "b.zip"], {"file": "b.zip", "deleted": True}),
    ]
    for argv, data in cases:
        result = runner.invoke(app, argv + ["--force", "--json"])
        assert result.exit_code == 0, (argv, result.output)
        assert json.loads(result.stdout) == {"status": "success", "data": data}


# ---- audio sfx -------------------------------------------------------------

class _SfxClient:
    server_url = "http://localhost:5002"

    def __init__(self, answer):
        self.answer = answer
        self.posted = []

    def post(self, path, json=None, **kwargs):
        self.posted.append((path, json))
        return self.answer

    def get(self, endpoint, **params):
        # Audio Foundry's job record, as GET /api/audio-foundry/jobs/<id> returns it.
        return {"id": "a" * 32, "intent": "fx", "status": "done", "progress": {},
                "result": {"path": "/out/rain.wav", "duration_s": 10.0, "sample_rate": 44100,
                           "meta": {}, "document_id": 5}}


def test_sfx_inline_answer_is_a_finished_file(monkeypatch):
    fake = _SfxClient({"path": "/out/rain.wav", "duration_s": 3.0, "sample_rate": 44100,
                       "meta": {}, "document_id": 4})
    monkeypatch.setattr("llx.commands.audio.get_client", lambda server=None: fake)
    played = []
    monkeypatch.setattr("llx.commands.audio.play_audio", lambda path, no_play=False: played.append(path))
    monkeypatch.setattr("llx.output.is_pipe", lambda: False)
    result = runner.invoke(app, ["audio", "sfx", "rain", "--seconds", "3"])
    assert result.exit_code == 0, result.output
    assert "Sound ready: rain.wav" in result.output and "started" not in result.output
    assert played == ["/out/rain.wav"]
    assert fake.posted[0][1] == {"prompt": "rain", "duration_s": 3.0, "async": True}


def test_sfx_queued_answer_and_wait(monkeypatch):
    queued = {"mode": "async", "job_id": "a" * 32, "status": "queued", "estimate_s": 12.0,
              "poll_url": "/jobs/" + "a" * 32}
    monkeypatch.setattr("llx.commands.audio.get_client", lambda server=None: _SfxClient(queued))
    listed = json.loads(runner.invoke(app, ["audio", "sfx", "rain", "--json"]).stdout)
    assert listed["data"]["job_id"] == "a" * 32
    waited = json.loads(runner.invoke(app, ["audio", "sfx", "rain", "--wait", "--json"]).stdout)
    assert waited["status"] == "success" and waited["data"]["path"] == "/out/rain.wav"


def test_fastapi_detail_becomes_the_error_message():
    from llx.client import _detail_text

    assert _detail_text("Audio Foundry is not running") == "Audio Foundry is not running"
    assert _detail_text([{"loc": ["body", "duration_s"], "msg": "Input should be less than or equal to 330"}]) \
        == "Input should be less than or equal to 330"
    assert _detail_text(None) is None
