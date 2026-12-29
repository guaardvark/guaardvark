"""Installing apt packages when the backend already runs as root (#681).

The published container images run the backend as root and ship neither sudo
nor pkexec, so the Settings › Agents Install button used to report "no way to
escalate" and hand back a `sudo apt-get …` line that the container cannot run.
As root, apt runs directly, and the hint names no sudo. A machine that is not
root keeps the sudo -> pkexec -> manual order.
"""

import os
import sys
import unittest
import unittest.mock
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
os.environ["GUAARDVARK_MODE"] = "test"

from flask import Flask  # noqa: E402

import backend.api.agent_control_api as api  # noqa: E402
from backend.utils import privileged_apt as pa  # noqa: E402

ALLOWED = frozenset({"xvfb"})


class _Result:
    def __init__(self, returncode=0, stderr=""):
        self.returncode = returncode
        self.stderr = stderr


def _yes():
    return True


def _no():
    return False


class TestRootMethod(unittest.TestCase):

    def test_root_comes_before_sudo_and_pkexec(self):
        self.assertEqual(pa.escalation_method(root_probe=_yes, sudo_probe=_yes, desktop_probe=_yes), "root")

    def test_not_root_keeps_todays_order(self):
        self.assertEqual(pa.escalation_method(root_probe=_no, sudo_probe=_yes, desktop_probe=_yes), "sudo")
        self.assertEqual(pa.escalation_method(root_probe=_no, sudo_probe=_no, desktop_probe=_yes), "pkexec")
        self.assertEqual(pa.escalation_method(root_probe=_no, sudo_probe=_no, desktop_probe=_no), "none")

    def test_root_runs_apt_without_sudo_or_pkexec(self):
        seen = []
        sudo_probe = unittest.mock.Mock(return_value=True)
        with patch("subprocess.run", side_effect=lambda cmd, *a, **k: seen.append(cmd) or _Result()):
            out = pa.run_privileged_apt(["xvfb"], allowed=ALLOWED, root_probe=_yes, sudo_probe=sudo_probe)
        self.assertEqual(out["method"], "root")
        self.assertTrue(out["ok"])
        self.assertEqual(seen[0][:2], ["/bin/sh", "-c"])
        sudo_probe.assert_not_called()

    def test_not_root_still_uses_sudo(self):
        seen = []
        with patch("subprocess.run", side_effect=lambda cmd, *a, **k: seen.append(cmd) or _Result()):
            out = pa.run_privileged_apt(["xvfb"], allowed=ALLOWED, root_probe=_no, sudo_probe=_yes)
        self.assertEqual(out["method"], "sudo")
        self.assertEqual(seen[0][:2], ["sudo", "-n"])

    def test_manual_command_as_root_names_no_sudo(self):
        self.assertEqual(pa.manual_apt_command(["xvfb"], root_probe=_yes),
                         "apt-get update && apt-get install -y xvfb")
        self.assertEqual(pa.manual_apt_command(["xvfb"], root_probe=_no),
                         "sudo apt-get update && sudo apt-get install -y xvfb")

    def test_running_as_root_reads_the_effective_uid(self):
        with patch("os.geteuid", return_value=0):
            self.assertTrue(pa.running_as_root())
        with patch("os.geteuid", return_value=1000):
            self.assertFalse(pa.running_as_root())


class TestAgentDisplayAsRoot(unittest.TestCase):

    def _client(self):
        app = Flask(__name__)
        app.register_blueprint(api.agent_control_bp, url_prefix="/api/agent-control")
        app.config["TESTING"] = True
        return app.test_client()

    def test_status_offers_install_as_root(self):
        which = lambda cmd: None if cmd in {"Xvfb", "firefox"} else f"/usr/bin/{cmd}"  # noqa: E731
        with patch("shutil.which", side_effect=which), \
             patch.object(api, "_running_as_root", return_value=True), \
             patch.object(api, "_passwordless_sudo_available", return_value=False), \
             patch.object(api, "_desktop_session_available", return_value=False):
            body = self._client().get("/api/agent-control/display-status").get_json()
        self.assertTrue(body["can_auto_install"])
        self.assertEqual(body["install_method"], "root")
        self.assertIsNone(body["manual_command"])

    def test_install_runs_as_root(self):
        seen = []
        with patch.object(api, "_running_as_root", return_value=True), \
             patch("subprocess.run", side_effect=lambda cmd, *a, **k: seen.append(cmd) or _Result()):
            out = api._run_privileged_apt(["xvfb"])
        self.assertEqual(out["method"], "root")
        self.assertEqual(seen[0][:2], ["/bin/sh", "-c"])


if __name__ == "__main__":
    unittest.main()
