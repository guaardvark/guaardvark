"""Timestamps leave the backend with an explicit offset, read in the convention they were stored in."""

import re
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.utils import clock

REPO = Path(__file__).resolve().parents[2]
OFFSET = re.compile(r"(Z|[+-]\d\d:\d\d)$")


def _instant(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


@pytest.fixture
def berlin(monkeypatch):
    """Run the test in a zone that is neither UTC nor the machine's, with daylight saving."""
    if not hasattr(time, "tzset"):
        pytest.skip("needs time.tzset")
    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def db_zone():
    saved = clock._db_zone
    yield clock.set_db_zone
    clock._db_zone = saved


def test_iso_local_carries_the_local_offset_and_instant(berlin):
    summer = clock.iso_local(datetime(2026, 7, 1, 12, 0, 0))
    winter = clock.iso_local(datetime(2026, 12, 1, 12, 0, 0))

    assert summer == "2026-07-01T12:00:00+02:00"
    assert winter == "2026-12-01T12:00:00+01:00"
    assert _instant(summer) == datetime(2026, 7, 1, 10, 0, tzinfo=timezone.utc)


def test_iso_local_keeps_sub_second_precision(berlin):
    assert clock.iso_local(datetime(2026, 7, 1, 12, 0, 0, 123456)) == "2026-07-01T12:00:00.123456+02:00"


def test_iso_local_keeps_the_instant_of_an_aware_value(berlin):
    text = clock.iso_local(datetime(2026, 7, 1, 10, 0, tzinfo=timezone.utc))

    assert text == "2026-07-01T12:00:00+02:00"


def test_iso_utc_reads_a_naive_value_as_utc(berlin):
    text = clock.iso_utc(datetime(2026, 7, 1, 10, 0, 0))

    assert text.endswith("Z")
    assert _instant(text) == datetime(2026, 7, 1, 10, 0, tzinfo=timezone.utc)


def test_naive_local_and_naive_utc_of_one_moment_agree(berlin):
    local = clock.iso_local(datetime(2026, 7, 1, 12, 0, 0))
    utc = clock.iso_utc(datetime(2026, 7, 1, 10, 0, 0))

    assert _instant(local) == _instant(utc)


def test_iso_db_reads_the_session_zone(berlin, db_zone):
    db_zone("Etc/UTC")
    assert _instant(clock.iso_db(datetime(2026, 7, 1, 10, 0))) == datetime(2026, 7, 1, 10, 0, tzinfo=timezone.utc)

    db_zone("America/New_York")
    assert _instant(clock.iso_db(datetime(2026, 7, 1, 6, 0))) == datetime(2026, 7, 1, 10, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("name", [None, "", "no/such zone"])
def test_iso_db_without_a_known_zone_reads_local_time(berlin, db_zone, name):
    db_zone(name)

    assert clock.iso_db(datetime(2026, 7, 1, 12, 0)) == "2026-07-01T12:00:00+02:00"


def test_now_iso_has_an_offset_and_is_now():
    text = clock.now_iso()

    assert OFFSET.search(text)
    assert abs((_instant(text) - datetime.now(timezone.utc)).total_seconds()) < 5


def test_iso_any(berlin):
    assert clock.iso_any(datetime(2026, 7, 1, 12, 0)) == "2026-07-01T12:00:00+02:00"
    assert clock.iso_any("2026-07-01T10:00:00Z") == "2026-07-01T10:00:00.000Z"
    assert clock.iso_any("2026-07-01T12:00:00") == "2026-07-01T12:00:00+02:00"
    assert clock.iso_any("2026-12-24") == "2026-12-24"
    assert clock.iso_any("soon") == "soon"
    assert clock.iso_any(None) is None


def test_task_to_dict_reads_each_column_in_its_own_convention(berlin):
    from backend.models import Task

    task = Task(
        name="t",
        status="pending",
        created_at=datetime(2026, 7, 1, 12, 0),  # local wall time
        due_date=datetime(2026, 7, 1, 10, 30),  # naive UTC, what the scheduler compares
        next_run_at=datetime(2026, 7, 1, 12, 30),  # local wall time
        updated_at=datetime(2026, 7, 1, 10, 5),  # naive UTC (the ORM default)
    )
    d = task.to_dict()

    for key in ("created_at", "due_date", "next_run_at", "updated_at"):
        assert OFFSET.search(d[key]), key
    assert _instant(d["due_date"]) == _instant(d["next_run_at"])
    assert _instant(d["updated_at"]) == datetime(2026, 7, 1, 10, 5, tzinfo=timezone.utc)


def test_task_updated_at_stored_as_session_time_is_not_read_as_utc(berlin, db_zone):
    from backend.models import Task

    db_zone("Europe/Berlin")
    # 12:05 read as UTC is 13:05 local, after the row was created at 12:00 local: read as UTC.
    task = Task(name="t", status="done", created_at=datetime(2026, 12, 1, 12, 0), updated_at=datetime(2026, 12, 1, 12, 5))
    assert _instant(task.to_dict()["updated_at"]) == datetime(2026, 12, 1, 12, 5, tzinfo=timezone.utc)

    # 10:30 read as UTC is 11:30 local, before the row existed: it was stored as session wall time.
    early = Task(name="t", status="done", created_at=datetime(2026, 12, 1, 12, 0), updated_at=datetime(2026, 12, 1, 10, 30))
    assert _instant(early.to_dict()["updated_at"]) == datetime(2026, 12, 1, 9, 30, tzinfo=timezone.utc)


def test_start_sh_does_not_pin_a_time_zone():
    text = (REPO / "start.sh").read_text()

    assert not re.search(r"^\s*(export\s+)?TZ=", text, re.M)


def test_docker_backend_gets_the_host_zone_unless_one_is_set():
    compose = (REPO / "docker-compose.yml").read_text()
    script = (REPO / "start-docker.sh").read_text()

    assert re.search(r"^\s+TZ: \$\{TZ:-\}$", compose, re.M)
    assert '[ -z "${TZ:-}" ] && [ -z "$(env_file_value TZ)" ]' in script
    assert "host_time_zone" in script
