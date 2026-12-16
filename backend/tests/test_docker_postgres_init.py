"""The Postgres container runs an init as PID 1 (#564).

Without one, Postgres itself is PID 1. A process started with `podman exec` /
`docker exec` that loses its parent (a health check cut off at its timeout) is
re-parented to the postmaster, and when it then dies by a signal (SIGPIPE from
a closed output pipe) the postmaster treats it as a crashed backend and
restarts every connection. A long Cast run then ends with PendingRollbackError.
Reproduced with the pgvector image; with an init as PID 1 the same orphan is
reaped by the init and Postgres keeps running.
"""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def _seconds(value: str) -> int:
    value = str(value).strip()
    units = {"s": 1, "m": 60}
    return int(value[:-1]) * units[value[-1]] if value[-1] in units else int(value)


def test_the_quadlet_runs_postgres_under_an_init():
    lines = (ROOT / "docker" / "quadlet" / "guaardvark-postgres.container").read_text().splitlines()
    assert "RunInit=true" in [line.strip() for line in lines]


def test_compose_runs_postgres_under_an_init():
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    assert compose["services"]["postgres"].get("init") is True


def test_the_compose_health_check_outlasts_a_short_stall():
    # Measured stalls were 46-128 s, far past 5 s; 30 s matches the Podman default.
    check = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]["postgres"]["healthcheck"]
    assert _seconds(check["timeout"]) >= 30
