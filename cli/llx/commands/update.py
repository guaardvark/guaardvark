"""`guaardvark update`: check for a newer signed release and install it.

Runs the same flow as Settings → Updates on the running install
(backend/services/update_service.py): the backend finds the newest release,
verifies its signature, and installs only that one. This command sends it no
URL, ref or version. Nothing contacts GitHub until the command is run.
"""

import time

import typer

from llx import output
from llx.client import LlxConnectionError, LlxError, get_client
from llx.global_opts import get_global_json, get_global_server
from llx.theme import make_console

console = make_console()

PIP_UPGRADE = "pip install --upgrade guaardvark"
_POLL_S = 2.0
_CHECK_TIMEOUT_S = 960
_APPLY_TIMEOUT_S = 2 * 3600


def _version_tuple(text):
    try:
        return tuple(int(part) for part in str(text).strip().split("."))
    except ValueError:
        return None


def cli_upgrade_hint(cli_version: str, backend_version: str, from_checkout: bool):
    """The one-line upgrade for a pip-installed CLI that is older than the
    install it talks to; None when there is nothing to say."""
    if from_checkout:
        return None
    mine, theirs = _version_tuple(cli_version), _version_tuple(backend_version)
    if mine is None or theirs is None or mine >= theirs:
        return None
    return (
        f"The guaardvark command itself is version {cli_version}; the install it talks to is "
        f"{backend_version}. Upgrade the command with: {PIP_UPGRADE}"
    )


def _cli_from_checkout() -> bool:
    import os

    import llx

    return os.path.isfile(llx._version_file)


def _wait(client, while_phase: str, timeout_s: float, tolerate_down: bool = False) -> dict:
    deadline = time.monotonic() + timeout_s
    status: dict = {}
    while time.monotonic() < deadline:
        try:
            status = client.get("/api/update/status").get("data") or {}
            if status.get("phase") != while_phase:
                return status
        except LlxConnectionError:
            if not tolerate_down:
                raise
        except LlxError:
            if not tolerate_down:
                raise
        time.sleep(_POLL_S)
    return status


def update(
    check_only: bool = typer.Option(False, "--check", help="Only check; install nothing"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Install without asking"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Check for a newer signed release of Guaardvark and install it."""
    import llx

    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    plain = not (json_out or output.is_pipe())

    try:
        client = get_client(server)
        status = client.get("/api/update/status").get("data") or {}

        hint = cli_upgrade_hint(llx.__version__, status.get("installed_version") or "", _cli_from_checkout())
        if hint and plain:
            output.print_warning(hint)

        if status.get("install_kind") == "container":
            message = (
                "This Guaardvark runs in a container, which can't replace itself. "
                f"Update it from the folder it was started from: {status.get('container_command')}"
            )
            if plain:
                console.print(message)
            else:
                output.print_json({"status": "container", "command": status.get("container_command")})
            return

        if plain:
            console.print(f"[llx.dim]Installed: {status.get('installed_version')}. Asking GitHub for the newest release...[/llx.dim]")
        client.post("/api/update/check")
        status = _wait(client, "checking", _CHECK_TIMEOUT_S)
        phase = status.get("phase")

        if phase == "refused":
            refusal = status.get("refusal") or {}
            output.print_error(refusal.get("message") or "The update check was refused.", code="UPDATE_REFUSED")
            raise typer.Exit(output.EXIT_ERROR)
        if phase != "available":
            if plain:
                output.print_success("You're on the newest release.")
            else:
                output.print_json({"status": "up_to_date", "data": status})
            return

        candidate = status.get("candidate") or {}
        if check_only:
            if plain:
                console.print(f"Version {candidate.get('version')} is ready to install: {candidate.get('notes_url')}")
                console.print("[llx.dim]Install it with: guaardvark update[/llx.dim]")
            else:
                output.print_json({"status": "available", "data": status})
            return

        output.confirm_destructive(
            f"Update to {candidate.get('version')} now? Guaardvark backs up its database and restarts.",
            force=yes, flag="--yes",
        )
        client.post("/api/update/apply")
        if plain:
            console.print(f"[llx.dim]Updating to {candidate.get('version')}. This restarts Guaardvark and takes a few minutes...[/llx.dim]")
        status = _wait(client, "applying", _APPLY_TIMEOUT_S, tolerate_down=True)
        outcome = status.get("phase")
        message = (status.get("apply") or {}).get("message") or f"Update ended as: {outcome}"
        if not plain:
            output.print_json({"status": outcome, "data": status})
        elif outcome == "updated":
            output.print_success(message)
        else:
            output.print_error(message, code="UPDATE_FAILED")
        if outcome != "updated":
            raise typer.Exit(output.EXIT_ERROR)

    except LlxConnectionError as e:
        if plain and not _cli_from_checkout():
            console.print(f"[llx.dim]To upgrade the guaardvark command itself: {PIP_UPGRADE}[/llx.dim]")
        raise output.fail(e)
    except LlxError as e:
        raise output.fail(e)
