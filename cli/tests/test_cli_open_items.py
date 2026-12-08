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
