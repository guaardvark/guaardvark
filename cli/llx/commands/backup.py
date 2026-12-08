"""Backup and restore commands."""

import typer
from pathlib import Path

from llx.client import get_client, long_request_timeout, LlxError
from llx.global_opts import get_global_server, get_global_json
from llx.theme import make_console
from llx import output

console = make_console()
backup_app = typer.Typer(help="Backup and restore system data.", no_args_is_help=True)


@backup_app.command("create")
def create_backup(
    backup_type: str = typer.Option("full", "--type", "-t", help="Backup type: full, data, code_release"),
    name: str = typer.Option(None, "--name", "-n", help="Custom backup name"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Create a system backup."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)

    try:
        client = get_client(server)

        from rich.live import Live
        from rich.spinner import Spinner

        payload = {"type": backup_type}
        if name:
            payload["name"] = name

        if not json_out and not output.is_pipe():
            with Live(Spinner("dots", text="[llx.dim]Creating backup...[/llx.dim]"), console=console, transient=True):
                data = client.post("/api/backups/create", json=payload, timeout=long_request_timeout("backup"))
        else:
            data = client.post("/api/backups/create", json=payload, timeout=long_request_timeout("backup"))

        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": data})
        else:
            filename = data.get("file", "?")
            output.print_success(f"Backup created: {filename}")

    except LlxError as e:
        raise output.fail(e)


@backup_app.command("list")
def list_backups(
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """List available backups on the server."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)

    try:
        client = get_client(server)
        data = client.get("/api/backups")
        backups = data.get("backups", [])

        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": {"backups": backups}})
        elif not backups:
            console.print("[llx.dim]No backups found.[/llx.dim]")
        else:
            from llx.theme import make_table
            import time

            table = make_table(title=f"Backups ({len(backups)})")
            table.add_column("Filename")
            table.add_column("Type")
            table.add_column("Size", justify="right")
            table.add_column("Created")
            total = 0
            for b in backups:
                if not isinstance(b, dict):
                    table.add_row(str(b), "", "", "")
                    continue
                size = b.get("size") or 0
                total += size
                when = b.get("modified")
                table.add_row(
                    str(b.get("name", "")) + (" (pinned)" if b.get("pinned") else ""),
                    str(b.get("type") or ""),
                    f"{size / 1e9:.2f} GB" if size >= 1e8 else f"{size / 1e6:.1f} MB",
                    time.strftime("%Y-%m-%d %H:%M", time.localtime(when)) if isinstance(when, (int, float)) else "",
                )
            console.print(table)
            console.print(f"[llx.dim]{total / 1e9:.1f} GB in all[/llx.dim]")

    except LlxError as e:
        raise output.fail(e)


@backup_app.command("download")
def download_backup(
    filename: str = typer.Argument(..., help="Backup filename to download"),
    dest: Path = typer.Option(Path("."), "--dest", "-d", help="Destination directory"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
):
    """Download a backup file from the server."""
    server = server or get_global_server()

    try:
        client = get_client(server)
        dest_file = dest / filename if dest.is_dir() else dest
        client.download(f"/api/backups/{filename}/download", dest_file, console=output.progress_console())
        output.print_success(f"Downloaded to {dest_file}")

    except LlxError as e:
        raise output.fail(e)


@backup_app.command("restore")
def restore_backup(
    file: Path = typer.Argument(..., help="Local backup ZIP file to restore"),
    force: bool = typer.Option(False, "--force", "-f", help="Skip confirmation"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Restore system from a backup file. This overwrites existing data."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)

    if not file.exists():
        output.print_error(f"File not found: {file}", code="INVALID_ARGUMENT")
        raise typer.Exit(1)

    if not str(file).endswith(".zip"):
        output.print_error("Only .zip backup files are supported.", code="INVALID_ARGUMENT")
        raise typer.Exit(1)

    output.confirm_destructive(f"Restore from {file.name}? This will overwrite existing data", force)

    try:
        client = get_client(server)

        from rich.live import Live
        from rich.spinner import Spinner

        if not json_out and not output.is_pipe():
            with Live(Spinner("dots", text="[llx.dim]Restoring backup...[/llx.dim]"), console=console, transient=True):
                data = client.upload("/api/backups/restore", file, timeout=long_request_timeout("backup"))
        else:
            data = client.upload("/api/backups/restore", file, timeout=long_request_timeout("backup"))

        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": data})
        else:
            output.print_success("Backup restored successfully")
            # Show summary of restored items
            summary = {k: v for k, v in data.items() if isinstance(v, int) and v > 0}
            if summary:
                output.print_kv(summary, title="Restored Items")

    except LlxError as e:
        raise output.fail(e)


@backup_app.command("delete")
def delete_backup(
    filename: str = typer.Argument(..., help="Backup filename to delete"),
    force: bool = typer.Option(False, "--force", "-f", help="Skip confirmation"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Delete a backup from the server."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)

    output.confirm_destructive(f"Delete backup {filename}?", force)

    try:
        client = get_client(server)
        client.delete(f"/api/backups/{filename}")
        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": {"file": filename, "deleted": True}})
        else:
            output.print_success(f"Deleted {filename}")

    except LlxError as e:
        raise output.fail(e)
