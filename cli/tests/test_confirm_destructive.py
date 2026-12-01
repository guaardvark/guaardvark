"""Deletes and restores stop without --force when nothing can ask first."""

import json

from typer.testing import CliRunner

from llx.main import app

runner = CliRunner()


class _Client:
    server_url = "http://localhost:5002"

    def __init__(self):
        self.deleted = []

    def delete(self, path):
        self.deleted.append(path)
        return {"success": True}


def test_delete_without_force_and_without_a_terminal_deletes_nothing(monkeypatch):
    client = _Client()
    monkeypatch.setattr("llx.commands.tasks.get_client", lambda server=None: client)
    result = runner.invoke(app, ["tasks", "delete", "5", "--json"])
    assert result.exit_code == 2
    assert client.deleted == []
    assert json.loads(result.stdout)["error"]["code"] == "CONFIRMATION_REQUIRED"


def test_force_deletes(monkeypatch):
    client = _Client()
    monkeypatch.setattr("llx.commands.tasks.get_client", lambda server=None: client)
    result = runner.invoke(app, ["tasks", "delete", "5", "--force", "--json"])
    assert result.exit_code == 0, result.output
    assert client.deleted == ["/api/tasks/5"]
