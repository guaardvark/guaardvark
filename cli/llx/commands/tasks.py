"""Task management commands — list, create, info, start, delete, download."""

from typing import Optional

import typer
from llx.client import get_client, LlxError
from llx.global_opts import get_global_json, get_global_server
from llx.theme import make_console
from llx import output

console = make_console()
tasks_app = typer.Typer(help="Task management (create, run, monitor)", no_args_is_help=True)

# The statuses the server stores; it ignores a filter that is not one of them.
STATUSES = ("pending", "waiting", "queued", "in-progress", "paused", "completed", "failed", "cancelled")


@tasks_app.command("list")
def tasks_list(
    status: str = typer.Option(None, "--status", help=f"Only this status: {', '.join(STATUSES)}"),
    limit: Optional[int] = typer.Option(None, "--limit", "-n", help="How many to list, newest first (default 20; 0 = all)"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """List tasks."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    if status == "running":
        status = "in-progress"
    if status and status not in STATUSES:
        output.print_error(f"Unknown status '{status}'. Use one of: {', '.join(STATUSES)}", code="USAGE")
        raise typer.Exit(output.EXIT_USAGE)
    try:
        api_client = get_client(server)
        params = {"status": status} if status else {}
        data = api_client.get("/api/tasks", **params)
        tasks = data if isinstance(data, list) else data.get("data", data.get("tasks", []))
        if not isinstance(tasks, list):
            tasks = []
        # The server returns every task; newest first and the cut happen here.
        tasks = sorted(tasks, key=lambda t: t.get("id") or 0, reverse=True)
        total = len(tasks)
        as_data = json_out or output.is_pipe()
        # Scripts get every task unless they ask for fewer; a terminal gets 20.
        shown = limit if (limit is not None or as_data) else 20
        if shown:
            tasks = tasks[:shown]

        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": {"tasks": tasks}})
            return

        rows = [{
            "id": t.get("id", ""),
            "name": t.get("name") or t.get("type") or "",
            "type": t.get("type") or "",
            "status": t.get("status", ""),
            "progress": f"{t.get('progress') or 0}%",
        } for t in tasks]
        output.print_listing(rows, columns=["id", "name", "type", "status", "progress"],
                             title=f"Tasks ({total})", total=total)

    except LlxError as e:
        raise output.fail(e)


@tasks_app.command("create")
def tasks_create(
    task_type: str = typer.Argument(..., help="Task type: content_generation, csv_generation, code_generation, file_generation"),
    prompt: str = typer.Argument(..., help="Task prompt/description"),
    name: str = typer.Option(None, "--name", "-n", help="Task name"),
    project_id: int = typer.Option(None, "--project", "-p", help="Project ID"),
    client_id: int = typer.Option(None, "--client", "-c", help="Client ID"),
    auto_start: bool = typer.Option(True, "--start/--no-start", help="Start task immediately (default: yes)"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Create a new task."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        api_client = get_client(server)
        body = {
            "type": task_type,
            "prompt_text": prompt,
            "name": name or f"{task_type}: {prompt[:50]}",
        }
        if project_id:
            body["project_id"] = project_id
        if client_id:
            body["client_id"] = client_id

        data = api_client.post("/api/tasks", json=body)
        result = data.get("data", data) if isinstance(data, dict) else data
        task_id = result.get("id", result.get("task_id", "?"))

        started, start_error = False, None
        if auto_start and task_id != "?":
            try:
                api_client.post(f"/api/tasks/{task_id}/start", json={})
                started = True
            except LlxError as start_err:
                start_error = start_err.message

        if json_out or output.is_pipe():
            payload = dict(result) if isinstance(result, dict) else {"task": result}
            payload["started"] = started
            if start_error:
                payload["start_error"] = start_error
            output.print_json({"status": "success", "data": payload})
            return

        output.print_success(f"Created task: {body['name']} (id: {task_id})")
        if started:
            console.print(f"  [llx.accent]Task started.[/llx.accent] Watch with: [bold]guaardvark tasks info {task_id}[/bold]")
        elif start_error:
            console.print(f"  [llx.warning]Not started: {start_error}[/llx.warning]")
        elif task_id != "?":
            output.print_hint(f"Start it with: guaardvark tasks start {task_id}")

    except LlxError as e:
        raise output.fail(e)


@tasks_app.command("info")
def tasks_info(
    task_id: int = typer.Argument(..., help="Task ID"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Show task details and progress."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        api_client = get_client(server)
        job = api_client.get(f"/api/jobs/task:{task_id}")
        meta = job.get("metadata") or {}

        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": job})
            return

        pct = job.get("progress")
        output.print_kv({
            "Task ID": task_id,
            "Name": job.get("label", ""),
            "Type": meta.get("task_type") or meta.get("type") or "",
            "Status": job.get("status", ""),
            "Progress": f"{pct:.0f}%" if isinstance(pct, (int, float)) else "—",
            "Error": job.get("error_message") or "—",
            "Output": meta.get("output_filename") or meta.get("output_file") or "—",
        }, title="Task Details")

    except LlxError as e:
        raise output.fail(e)


@tasks_app.command("start")
def tasks_start(
    task_id: int = typer.Argument(..., help="Task ID to start"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Start or restart a task."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        api_client = get_client(server)
        data = api_client.post(f"/api/tasks/{task_id}/start")
        msg = data.get("message", f"Task {task_id} started.")
        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": data})
        else:
            output.print_success(msg)
            console.print(f"  Watch progress: [bold]guaardvark jobs watch {task_id}[/bold]")
    except LlxError as e:
        raise output.fail(e)


@tasks_app.command("download")
def tasks_download(
    task_id: int = typer.Argument(..., help="Task ID"),
    dest: str = typer.Option(".", "--dest", "-d", help="Destination directory"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Download task output file."""
    from pathlib import Path
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        api_client = get_client(server)
        # Get file info first
        info = api_client.get(f"/api/tasks/{task_id}/file-info")
        file_info = info.get("data", info)
        # The name comes from the server; keep it inside the destination.
        filename = Path(str(file_info.get("filename") or "")).name or f"task_{task_id}_output"
        dest_path = Path(dest) / filename
        api_client.download(f"/api/tasks/{task_id}/download", dest_path)
        if json_out or output.is_pipe():
            output.print_json(
                {"status": "success", "data": {"task_id": task_id, "destination": str(dest_path)}}
            )
        else:
            output.print_success(f"Downloaded: {dest_path}")
    except LlxError as e:
        raise output.fail(e)


@tasks_app.command("delete")
def tasks_delete(
    task_id: int = typer.Argument(..., help="Task ID"),
    force: bool = typer.Option(False, "--force", "-f", help="Skip confirmation"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Delete a task."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    output.confirm_destructive(f"Delete task {task_id}?", force)
    try:
        api_client = get_client(server)
        api_client.delete(f"/api/tasks/{task_id}")
        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": {"task_id": task_id, "deleted": True}})
        else:
            output.print_success(f"Deleted task {task_id}")
    except LlxError as e:
        raise output.fail(e)
