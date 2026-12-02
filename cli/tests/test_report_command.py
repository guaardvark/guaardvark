"""`guaardvark report`: writes the zip, prints where, sends nothing."""

import json
import zipfile
from pathlib import Path

from typer.testing import CliRunner

from llx.commands import report as report_module
from llx.main import app

REPO = Path(__file__).resolve().parents[2]


def test_the_issue_link_carries_no_local_data():
    assert report_module.ISSUE_URL == "https://github.com/guaardvark/guaardvark/issues/new?template=bug_report.yml"


def test_with_the_backend_down_the_report_is_built_from_the_install(tmp_path, monkeypatch):
    install = tmp_path / "install"
    (install / "backend" / "services").mkdir(parents=True)
    (install / "logs").mkdir()
    (install / "backend" / "services" / "problem_report.py").write_text(
        (REPO / "backend" / "services" / "problem_report.py").read_text())
    (install / "VERSION").write_text("3.9.0\n")
    (install / ".env").write_text("GUAARDVARK_API_KEY=gvk_live_0123456789abcdef\n")
    (install / "logs" / "backend.log").write_text("INFO key gvk_live_0123456789abcdef\n")
    monkeypatch.setenv("GUAARDVARK_ROOT", str(install))
    monkeypatch.setattr(report_module, "_from_backend", lambda server, dest: False)

    out = tmp_path / "out" / "report.zip"
    result = CliRunner().invoke(app, ["report", "--output", str(out), "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data == {"path": str(out), "source": "install", "issue_url": report_module.ISSUE_URL, "sent": False}
    with zipfile.ZipFile(out) as archive:
        assert "gvk_live" not in archive.read("logs/backend_tail.txt").decode()


def test_no_backend_and_no_install_is_an_error_that_says_what_to_do(tmp_path, monkeypatch):
    monkeypatch.setattr(report_module, "_from_backend", lambda server, dest: False)
    monkeypatch.setattr("llx.config.install_root", lambda server=None: None)
    result = CliRunner().invoke(app, ["report", "--output", str(tmp_path), "--json"])
    assert result.exit_code == 3
    assert "GUAARDVARK_ROOT" in result.output
