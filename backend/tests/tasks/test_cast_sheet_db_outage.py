"""A Cast sheet survives a short database outage (#576).

When Postgres dropped its connections mid-sheet, the commit after a shot raised
PendingRollbackError, the task died, the shot in flight stayed ``generating``
and every later shot ``pending``, with nothing rendering.
"""
from contextlib import contextmanager
from pathlib import Path

import pytest

try:
    from flask import Flask
    from sqlalchemy.exc import OperationalError
    from backend.models import Subject, SubjectSample, db
    import backend.tasks.character_generation_tasks as cg
except Exception:
    pytest.skip("Backend modules not available", allow_module_level=True)


@pytest.fixture
def app(tmp_path):
    app = Flask(__name__)
    app.config.update({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                       "STORAGE_DIR": str(tmp_path)})
    db.init_app(app)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


@contextmanager
def _fake_gpu_session(*a, **k):
    yield


class _FakeGate:
    @contextmanager
    def gpu_exclusive(self, *a, **k):
        yield


def _fake_render(*, output_path, **k):
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    Path(output_path).write_bytes(b"\x89PNG\r\n\x1a\n")
    return output_path


def _sheet(app, tmp_path, monkeypatch, shots=3):
    with app.app_context():
        s = Subject(name="Sage Harlow", kind="character", trigger_word="sage_harlow")
        db.session.add(s)
        db.session.commit()
        for i in range(shots):
            db.session.add(SubjectSample(subject_id=s.id, index=i, status="planned",
                                         approved=False, image_prompt=f"planned shot {i}"))
        db.session.commit()
        sid = s.id
    monkeypatch.setattr("backend.services.plugin_bridge.ensure_plugins_for_stage", lambda *a, **k: None)
    monkeypatch.setattr("backend.services.job_operation_gate.get_gate", lambda: _FakeGate())
    monkeypatch.setattr("backend.services.gpu_resource_policy.gpu_session", _fake_gpu_session)
    monkeypatch.setattr("backend.services.offline_image_generator.get_image_generator",
                        lambda *a, **k: object())
    monkeypatch.setattr(cg, "_render_cast_still", _fake_render)
    monkeypatch.setattr(cg, "_verify_angle_relabel_regen", lambda **k: {})
    monkeypatch.setattr(cg, "_sample_output_dir", lambda s: Path(tmp_path) / str(s))
    monkeypatch.setattr(cg, "_sleep", lambda s: None)
    return sid


def _outage(exc_msg="server closed the connection unexpectedly"):
    return OperationalError("COMMIT", {}, Exception(exc_msg))


def _flaky_commit(monkeypatch, when):
    """Fail the first commit for which ``when(dirty rows)`` holds, once."""
    real = db.session.commit
    state = {"failed": 0, "armed": False}

    def commit():
        dirty = [o for o in list(db.session.dirty) if isinstance(o, SubjectSample)]
        if not state["failed"] and when(dirty, state):
            state["failed"] += 1
            raise _outage()
        return real()

    monkeypatch.setattr(db.session, "commit", commit)
    return state


def _fail_first_commit_after_a_render(monkeypatch):
    """The image is on disk, then the commit that would record it fails once."""
    holder = {}

    def render(**k):
        holder["state"]["armed"] = True
        return _fake_render(**k)

    monkeypatch.setattr(cg, "_render_cast_still", render)
    holder["state"] = _flaky_commit(monkeypatch, lambda dirty, st: st["armed"])
    return holder["state"]


def _rows(app, sid):
    with app.app_context():
        return [(r.status, bool(r.image_path))
                for r in SubjectSample.query.filter_by(subject_id=sid).order_by(SubjectSample.index)]


def test_outage_after_the_image_landed_records_the_shot_and_carries_on(app, tmp_path, monkeypatch):
    sid = _sheet(app, tmp_path, monkeypatch)
    state = _fail_first_commit_after_a_render(monkeypatch)
    with app.app_context():
        out = cg.generate_samples(sid, append=True)
    assert state["failed"] == 1
    assert out["done"] == 3 and out["failed"] == 0
    assert _rows(app, sid) == [("done", True)] * 3


def test_outage_before_the_image_puts_the_shot_back_and_renders_it_again(app, tmp_path, monkeypatch):
    sid = _sheet(app, tmp_path, monkeypatch)
    state = _flaky_commit(monkeypatch, lambda dirty, st: any(r.status == "generating" for r in dirty))
    renders = []
    monkeypatch.setattr(cg, "_render_cast_still",
                        lambda **k: renders.append(Path(k["output_path"]).name) or _fake_render(**k))
    with app.app_context():
        out = cg.generate_samples(sid, append=True)
    assert state["failed"] == 1
    # Shot 0 lost its "generating" commit, so it was rendered after the others.
    assert renders == ["sample_1.png", "sample_2.png", "sample_0.png"]
    assert out["done"] == 3
    assert _rows(app, sid) == [("done", True)] * 3


def test_an_older_image_at_the_same_path_is_not_taken_for_this_shot(app, tmp_path, monkeypatch):
    import os
    sid = _sheet(app, tmp_path, monkeypatch, shots=1)
    old = Path(tmp_path) / str(sid) / "sample_0.png"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_bytes(b"old")
    os.utime(old, (1_000_000, 1_000_000))
    _flaky_commit(monkeypatch, lambda dirty, st: any(r.status == "generating" for r in dirty))
    with app.app_context():
        out = cg.generate_samples(sid, append=True)
    assert out["done"] == 1
    assert old.read_bytes() != b"old"  # rendered again, not recorded from the old file


def test_database_gone_past_the_window_ends_the_job_and_closes_its_rows(app, tmp_path, monkeypatch):
    sid = _sheet(app, tmp_path, monkeypatch)
    monkeypatch.setattr(cg, "DB_OUTAGE_WINDOW_S", 0.0)
    _fail_first_commit_after_a_render(monkeypatch)
    real_execute = db.session.execute
    tries = {"n": 0}

    def execute(*a, **k):
        # The one try the zero window allows finds the database still gone.
        tries["n"] += 1
        if tries["n"] == 1:
            raise _outage("could not connect to server")
        return real_execute(*a, **k)

    monkeypatch.setattr(db.session, "execute", execute)
    errors = []

    class _Progress:
        def __getattr__(self, name):
            return lambda *a, **k: errors.append(a) if name == "error_process" else None

    monkeypatch.setattr(cg, "get_unified_progress", lambda: _Progress(), raising=False)
    monkeypatch.setattr("backend.utils.unified_progress_system.get_unified_progress", lambda: _Progress())
    with app.app_context():
        out = cg.generate_samples(sid, job_id="job-1", append=True)
    assert "unreachable" in out["error"]
    assert errors and "unreachable" in errors[0][1]
    statuses = [st for st, _ in _rows(app, sid)]
    assert "pending" not in statuses and "generating" not in statuses
