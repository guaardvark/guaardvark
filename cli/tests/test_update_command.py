"""`guaardvark update`: the upgrade hint for a pip-installed command."""

from llx.commands.update import PIP_UPGRADE, cli_upgrade_hint


def test_an_older_pip_installed_command_gets_the_one_line_upgrade():
    hint = cli_upgrade_hint("3.8.0", "3.9.0", from_checkout=False)
    assert hint and hint.endswith(PIP_UPGRADE)


def test_a_command_run_from_the_checkout_updates_with_it():
    assert cli_upgrade_hint("3.8.0", "3.9.0", from_checkout=True) is None


def test_no_hint_when_the_command_is_current_or_a_version_is_unknown():
    assert cli_upgrade_hint("3.9.0", "3.9.0", from_checkout=False) is None
    assert cli_upgrade_hint("3.10.0", "3.9.0", from_checkout=False) is None
    assert cli_upgrade_hint("unknown", "3.9.0", from_checkout=False) is None
    assert cli_upgrade_hint("3.8.0", "", from_checkout=False) is None
