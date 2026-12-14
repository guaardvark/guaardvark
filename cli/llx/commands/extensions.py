"""Extensions from the catalog (Mr. McBeak): list, add, status."""

import time

import typer

from llx import output
from llx.client import LlxError, get_client
from llx.global_opts import get_global_json, get_global_server
from llx.theme import make_console

console = make_console()
extensions_app = typer.Typer(
    help="Extensions that live in their own repository (Mr. McBeak): install them in one step",
    no_args_is_help=True,
)

_STATE_TEXT = {
    "not_installed": "not installed",
    "installing": "installing",
    "needs_restart": "installed, restart to finish",
    "installed": "installed",
    "failed": "failed",
}


def _client(server):
    return get_client(server or get_global_server())


def _unwrap(data):
    return data.get("data", data) if isinstance(data, dict) else data


@extensions_app.command("list")
def extensions_list(
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """The extensions you can install, and whether each is installed."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        items = _unwrap(_client(server).get("/api/extensions/catalog")).get("extensions", [])
        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": {"extensions": items}})
            return
        rows = [{"id": e["id"], "name": e["name"], "state": _STATE_TEXT.get(e["state"], e["state"]),
                 "download": f"{e.get('download_gb', 0):g} GB"} for e in items]
        output.print_table(rows, columns=["id", "name", "state", "download"], title="Extensions")
        output.print_hint("Install one with: guaardvark extensions add <id>")
    except LlxError as e:
        raise output.fail(e)


def _show(st: dict) -> None:
    output.print_kv({
        "Extension": f"{st['name']} ({st['id']})",
        "State": _STATE_TEXT.get(st["state"], st["state"]),
        "Step": st.get("detail") or st.get("step") or "",
        "Checkout": st.get("checkout", ""),
    })
    for w in st.get("warnings") or []:
        output.print_warning(w)
    if st["state"] == "failed":
        output.print_error(st.get("error") or "Install failed", code=st.get("error_code") or "FAILED")
        output.print_hint(f"Full output: {st.get('log')}")
    elif st["state"] == "needs_restart":
        output.print_hint("Restart Guaardvark to finish: ./stop.sh && ./start.sh (or Restart in the web UI)")


@extensions_app.command("status")
def extensions_status(
    ext_id: str = typer.Argument(..., help="Extension id, e.g. mcbeak"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Where an install is, or whether the extension is installed."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        st = _unwrap(_client(server).get(f"/api/extensions/{ext_id}/status"))
        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": st})
            return
        _show(st)
    except LlxError as e:
        raise output.fail(e)


@extensions_app.command("add")
def extensions_add(
    ext_id: str = typer.Argument(..., help="Extension id, e.g. mcbeak"),
    wait: bool = typer.Option(True, "--wait/--no-wait", help="Follow the install until it ends"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Install an extension: download it, run its setup, add it to Guaardvark."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    client = _client(server)
    try:
        st = _unwrap(client.post(f"/api/extensions/{ext_id}/install"))
        if wait:
            last = None
            with console.status("Installing…") as spinner:
                while st.get("state") == "installing":
                    line = st.get("detail") or st.get("step") or ""
                    if line != last:
                        spinner.update(f"{st['name']}: {line}"[:120])
                        last = line
                    time.sleep(2)
                    st = _unwrap(client.get(f"/api/extensions/{ext_id}/status"))
        if json_out or output.is_pipe():
            output.print_json({"status": "success" if st["state"] != "failed" else "error", "data": st})
            if st["state"] == "failed":
                raise typer.Exit(6)
            return
        if st["state"] in ("needs_restart", "installed"):
            output.print_success(f"{st['name']} is installed.")
        _show(st)
        if st["state"] == "failed":
            raise typer.Exit(6)
    except LlxError as e:
        raise output.fail(e)
