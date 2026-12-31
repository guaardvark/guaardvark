"""One allow-list for apps the agent may open: config.ALLOWED_APPS.

The desktop automation service used to keep a second copy that had drifted
(no vlc); ptyxis, the terminal current Ubuntu ships, was on neither.
"""

import os
import subprocess
import sys
from pathlib import Path

from backend import config
from backend.services import desktop_automation_service as das

ROOT = Path(__file__).resolve().parents[2]


def test_ptyxis_is_allowed_and_a_made_up_program_is_refused():
    service = das.DesktopAutomationService.get_instance()
    assert service._check_app_allowed("ptyxis")
    assert not service._check_app_allowed("not-a-real-program")


def test_both_modules_share_one_list():
    assert das.ALLOWED_APPS is config.ALLOWED_APPS
    assert "ptyxis" in config.ALLOWED_APPS and "vlc" in config.ALLOWED_APPS


def test_the_env_var_adds_to_the_list_once():
    code = (
        "from backend.services import desktop_automation_service as das\n"
        "assert das.ALLOWED_APPS.count('my-app') == 1, das.ALLOWED_APPS\n"
        "assert 'my-app' in das.ALLOWED_APPS\n"
    )
    env = {**os.environ, "GUAARDVARK_ALLOWED_APPS": "my-app"}
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
