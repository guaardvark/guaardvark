"""backend/services/problem_report.py: the zip attached to a bug report holds no secret."""

import json
import zipfile
from pathlib import Path

import pytest

from backend.services import problem_report as pr

KEY = "gvk_live_0123456789abcdefSECRET"
ENV = f"""# comment
GUAARDVARK_API_KEY={KEY}
DATABASE_URL=postgresql://guaardvark:hunter2pass@localhost:5432/guaardvark
export HF_TOKEN='hf_abcdefghijklmnopqrstuvwxyz012345'
ODD_NAME=plainlookingbutprivatevalue
FLASK_PORT=5000
POSTGRES_DB=guaardvark
"""
LOG = f"""INFO boot with key {KEY} on port 5000
INFO db postgresql://guaardvark:hunter2pass@localhost:5432/guaardvark
INFO GET https://example.org/api?api_key=ZZZZ1111YYYY2222&x=1 Authorization: Bearer abcdefghijklmnop123456
INFO odd plainlookingbutprivatevalue and ghp_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
ERROR "password": "s3cretpw!" and OPENAI_API_KEY=sk-proj-abcdefghijklmnopqrstuvwx
INFO mail someone@example.org loaded model guaardvark-default
"""
SECRETS = (KEY, "hunter2pass", "hf_abcdefghijklmnopqrstuvwxyz012345", "plainlookingbutprivatevalue",
           "ZZZZ1111YYYY2222", "abcdefghijklmnop123456", "ghp_aaaa", "s3cretpw", "sk-proj-", "someone@example.org")


@pytest.fixture
def install(tmp_path):
    root = tmp_path / "install"
    (root / "logs").mkdir(parents=True)
    (root / ".env").write_text(ENV)
    (root / "VERSION").write_text("3.9.0\n")
    (root / "logs" / "backend.log").write_text(LOG)
    return root


def _zip_text(path):
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name).decode("utf-8") for name in archive.namelist()}


def test_no_secret_reaches_the_zip(install, tmp_path):
    out = pr.build_report(tmp_path / "out" / "report.zip", install, extra={"note": f"key is {KEY}"})
    files = _zip_text(out["path"])
    assert set(files) == {"README.txt", "report.json", "logs/backend_tail.txt"}
    for text in files.values():
        for secret in SECRETS:
            assert secret not in text


def test_the_log_keeps_what_a_maintainer_needs(install, tmp_path):
    files = _zip_text(pr.build_report(tmp_path / "report.zip", install)["path"])
    log = files["logs/backend_tail.txt"]
    assert "on port 5000" in log
    assert "api_key=[redacted]&x=1" in log
    assert "loaded model guaardvark-default" in log


def test_the_report_names_settings_without_their_values(install, tmp_path):
    report = json.loads(_zip_text(pr.build_report(tmp_path / "report.zip", install)["path"])["report.json"])
    assert "GUAARDVARK_API_KEY" in report["env_names"] and "HF_TOKEN" in report["env_names"]
    assert report["system"]["guaardvark_version"] == "3.9.0"
    assert report["system"]["install_kind"] == "package"
    assert report["system"]["commit"] is None


def test_the_home_folder_and_account_name_are_removed(monkeypatch):
    monkeypatch.setattr(pr.Path, "home", classmethod(lambda cls: Path("/home/somebody")))
    monkeypatch.setattr(pr.getpass, "getuser", lambda: "somebody")
    monkeypatch.setattr(pr.platform, "node", lambda: "workstation-7")
    text = pr.redact("open /home/somebody/docs/a.pdf on workstation-7; /home/somebody/x")
    assert "somebody" not in text and "workstation-7" not in text
    assert text.startswith("open ~/docs/a.pdf on [host]")


def test_ordinary_values_are_not_searched_for(install):
    values = pr.secret_values(install / ".env", environ={})
    assert "5000" not in values and "guaardvark" not in values
    assert KEY in values and "plainlookingbutprivatevalue" in values


def test_secrets_named_in_the_process_environment_are_removed_too(tmp_path):
    values = pr.secret_values(None, environ={"MY_SERVICE_TOKEN": "tok-abcdef123", "HOME_DIR": "/srv/app"})
    assert values == ["tok-abcdef123"]


def test_a_long_log_is_read_from_its_end(tmp_path):
    log = tmp_path / "big.log"
    log.write_text("".join(f"line {n}\n" for n in range(100000)))
    lines = pr.tail_lines(log, 400)
    assert len(lines) == 400 and lines[-1] == "line 99999"


def test_the_diagnostics_export_keeps_folders_but_not_keys():
    text = pr.redact(f"storage at /srv/guaardvark/data, key {KEY}", [KEY], personal=False)
    assert text == "storage at /srv/guaardvark/data, key [redacted]"
