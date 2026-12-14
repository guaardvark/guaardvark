"""The image puts /app on PYTHONPATH, so the Celery workers can import `plugins`.

The workers start as `celery -A backend.celery_app.celery worker`. The `celery`
script puts the working folder on sys.path only while it loads the app, so a
task that imports from `plugins` later (Cast LoRA training) failed in the
container with "No module named 'plugins'". start.sh sets PYTHONPATH for a
source install; the image has to do the same.
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _env(dockerfile: str, name: str) -> str:
    for line in dockerfile.splitlines():
        if line.startswith(f"ENV {name}="):
            return line.split("=", 1)[1].strip()
    raise AssertionError(f"{name} is not set in the image")


def test_the_image_puts_the_app_folder_on_pythonpath():
    dockerfile = (ROOT / "docker" / "Dockerfile.backend").read_text()
    root = _env(dockerfile, "GUAARDVARK_ROOT")
    assert root in _env(dockerfile, "PYTHONPATH").split(":")


def test_the_workers_start_from_the_celery_script():
    # The reason PYTHONPATH is needed; if they ever start with `python -m celery`
    # from /app, the working folder stays on sys.path and this can be revisited.
    for path in (ROOT / "docker-compose.yml", ROOT / "docker" / "quadlet" / "guaardvark-backend.container"):
        assert "celery -A backend.celery_app.celery worker" in path.read_text()


def test_plugins_import_from_another_folder_only_with_pythonpath(tmp_path):
    code = "import plugins.lora_trainer"
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    without = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert "No module named 'plugins'" in without.stderr
    with_path = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env={**env, "PYTHONPATH": str(ROOT)},
                               capture_output=True, text=True)
    assert with_path.returncode == 0, with_path.stderr
