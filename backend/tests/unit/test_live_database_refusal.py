"""The root conftest's database guard: a run needs a test database."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]


def _root_conftest():
    path = REPO_ROOT / "conftest.py"
    for mod in list(sys.modules.values()):
        file = getattr(mod, "__file__", None)
        if file and Path(file).resolve() == path:
            return mod
    raise AssertionError("the root conftest is not loaded")


@pytest.fixture
def dsn_rule(monkeypatch, tmp_path):
    """The database rule, reading .env from an empty folder instead of this checkout."""
    root = _root_conftest()
    monkeypatch.setattr(root, "_REPO_ROOT", tmp_path)
    monkeypatch.delenv("GUAARDVARK_ROOT", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    def problem(url=None, dotenv=None):
        if url is not None:
            monkeypatch.setenv("DATABASE_URL", url)
        if dotenv is not None:
            (tmp_path / ".env").write_text(f"DATABASE_URL={dotenv}\n")
        return root._live_database_problem()

    return problem


@pytest.mark.parametrize("url", [
    "postgresql://nobody@127.0.0.1:1/none",
    "postgresql://app:secret@db.invalid:5432/live",
    "postgresql://guaardvark:pw@localhost:5432/guaardvark_test",
    "postgres://u@localhost/test",
    "postgresql://u@localhost:5433/scratch_lane",
])
def test_a_test_database_is_accepted(dsn_rule, url):
    assert dsn_rule(url) is None


@pytest.mark.parametrize("url", [
    "postgresql://guaardvark:guaardvark@localhost:5432/guaardvark",
    "postgresql://u:pw@db.example.com:5432/production",
    "postgresql://u@localhost/contest",
])
def test_an_unmarked_database_is_refused(dsn_rule, url):
    assert dsn_rule(url) is not None


def test_no_url_means_the_built_in_default_and_is_refused(dsn_rule):
    assert "built-in default" in dsn_rule()


def test_a_url_only_in_dotenv_is_refused(dsn_rule):
    problem = dsn_rule(dotenv="postgresql://u:pw@localhost:5432/guaardvark_test")
    assert ".env" in problem and "u:***@" in problem and "pw" not in problem


def test_the_checkouts_own_database_is_refused_even_when_named_test(dsn_rule):
    problem = dsn_rule(url="postgresql://other@127.0.0.1/guaardvark_test",
                       dotenv="postgresql://u:pw@localhost:5432/guaardvark_test")
    assert "own database" in problem


def test_a_url_config_would_ignore_is_refused(dsn_rule):
    assert "built-in default" in dsn_rule("sqlite:///:memory:")


def test_a_run_without_a_test_database_stops_before_collecting():
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "PYTEST_CURRENT_TEST")}
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--co", "-p", "no:cacheprovider", __file__],
        cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=120,
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode == 4, out
    assert "Refusing to run tests against a database that is not a test database" in out
    assert "collected" not in out
