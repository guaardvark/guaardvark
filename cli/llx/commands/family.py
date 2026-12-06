"""Interconnector family network management — list nodes, sync, health checks."""

import time
import typer

from llx.client import get_client, LlxError
from llx.global_opts import get_global_json, get_global_server
from llx.theme import make_console, make_panel, make_table, ICON_ONLINE, ICON_OFFLINE, ICON_SUCCESS, ICON_WARNING
from llx import output

console = make_console()
family_app = typer.Typer(help="Interconnector family network management", no_args_is_help=True)


def _node_name(node: dict) -> str:
    return node.get("node_name") or node.get("name") or str(node.get("node_id", "?"))[:12]


def _node_online(node: dict) -> bool:
    if "online" in node:
        return bool(node["online"])
    return bool(node.get("is_online", node.get("status") == "online"))


def _unwrap_nodes(data: dict) -> list:
    nodes = data.get("nodes", data.get("data", []))
    if isinstance(nodes, dict):
        nodes = nodes.get("nodes", [])
    return nodes or []


@family_app.command("list")
def family_list(
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """List all family nodes and their sync status."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        client = get_client(server)
        data = client.get("/api/interconnector/nodes")
        nodes = _unwrap_nodes(data)

        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": {"nodes": nodes}})
            return

        if not nodes:
            console.print("[llx.dim]No family members registered.[/llx.dim]")
            console.print("[llx.dim]Use the Settings UI or API to register nodes.[/llx.dim]")
            return

        table = make_table(title="Family Network")
        table.add_column("Name", style="llx.accent")
        table.add_column("Host")
        table.add_column("Port", justify="right")
        table.add_column("Status")
        table.add_column("Last Sync")
        table.add_column("Role")

        for node in nodes:
            name = _node_name(node)
            host = node.get("host", "?")
            port = str(node.get("port", "?"))
            is_online = _node_online(node)
            icon = ICON_ONLINE if is_online else ICON_OFFLINE
            status_style = "llx.status.online" if is_online else "llx.status.offline"
            status_text = f"[{status_style}]{icon} {'Online' if is_online else 'Offline'}[/{status_style}]"

            last_sync = (node.get("last_sync_time") or node.get("last_sync_at")
                         or node.get("last_heartbeat") or node.get("last_seen_at") or "Never")
            if isinstance(last_sync, str) and "T" in last_sync:
                last_sync = last_sync.split("T")[0] + " " + last_sync.split("T")[1][:5]

            role = str(node.get("node_mode") or node.get("role") or "member").capitalize()
            table.add_row(name, host, port, status_text, str(last_sync), role)

        console.print(table)
        console.print(f"\n[llx.dim]{len(nodes)} node(s) in family[/llx.dim]")

    except LlxError as e:
        raise output.fail(e)


@family_app.command("status")
def family_status(
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Show interconnector status and network health."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        client = get_client(server)
        data = client.get("/api/interconnector/status")
        status_data = data.get("data", data)
        # The API nests the fields one level further, under "status".
        if isinstance(status_data.get("status"), dict):
            status_data = status_data["status"]

        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": status_data})
            return

        enabled = status_data.get("is_enabled", status_data.get("enabled", False))
        role = status_data.get("node_mode") or status_data.get("role") or "unknown"
        pending = status_data.get("pending_updates", 0)

        lines = []
        e_icon = ICON_ONLINE if enabled else ICON_OFFLINE
        e_style = "llx.status.online" if enabled else "llx.status.offline"
        lines.append(f"[{e_style}]{e_icon} Interconnector {'Enabled' if enabled else 'Disabled'}[/{e_style}]")
        if status_data.get("node_name"):
            lines.append(f"[llx.kv.key]This node:[/llx.kv.key]   {status_data['node_name']}")
        lines.append(f"[llx.kv.key]Role:[/llx.kv.key]        {role}")
        if status_data.get("connection_status"):
            lines.append(f"[llx.kv.key]Connection:[/llx.kv.key]  {status_data['connection_status']}")
        auto = status_data.get("auto_sync_enabled")
        if auto is not None:
            every = status_data.get("sync_interval_seconds")
            lines.append(f"[llx.kv.key]Auto sync:[/llx.kv.key]   "
                         + (f"every {every}s" if auto and every else ("on" if auto else "off")))
        lines.append(f"[llx.kv.key]Last sync:[/llx.kv.key]   {status_data.get('last_sync_time') or 'never'}")
        if pending:
            lines.append(f"[llx.warning]{ICON_WARNING} Pending updates: {pending}[/llx.warning]")

        console.print(make_panel("\n".join(lines), title="Interconnector"))

    except LlxError as e:
        raise output.fail(e)


def _print_preflight(check: dict) -> None:
    """Warnings of the sync preflight, one line each."""
    for warning in check.get("warnings") or []:
        style = "llx.warning" if warning.get("level") == "warning" else "llx.dim"
        mark = f"{ICON_WARNING} " if warning.get("level") == "warning" else ""
        console.print(f"  [{style}]{mark}{warning.get('message', '')}[/{style}]", highlight=False)


@family_app.command("sync")
def family_sync(
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Sync this machine with its master now (run it on a client node)."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        client = get_client(server)
        quiet = json_out or output.is_pipe()
        if not quiet:
            console.print("[llx.accent]Syncing with the master...[/llx.accent]")
        data = client.post("/api/interconnector/sync/manual", json={})
        result = data.get("data", data)

        if quiet:
            output.print_json({"status": "success", "data": result})
            return

        summary = result.get("summary") or result
        errors = summary.get("total_errors", 0)
        output.print_success(
            f"Sync complete. {summary.get('total_processed', 0)} item(s) processed: "
            f"{summary.get('total_created', 0)} created, {summary.get('total_updated', 0)} updated, "
            f"{summary.get('total_conflicts', 0)} conflict(s)."
        )
        if errors:
            output.print_warning(f"{errors} item(s) failed. See: guaardvark logs tail")

    except LlxError as e:
        raise output.fail(e)


@family_app.command("health")
def family_health(
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Check connectivity to all family nodes."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        client = get_client(server)
        data = client.get("/api/interconnector/nodes")
        nodes = _unwrap_nodes(data)

        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": {"nodes": nodes}})
            return

        if not nodes:
            console.print("[llx.dim]No family members to check.[/llx.dim]")
            return

        console.print("[llx.accent]Checking family node health...[/llx.accent]\n")
        online = 0
        for node in nodes:
            name = _node_name(node)
            host = node.get("host", "?")
            port = node.get("port", "?")
            is_online = _node_online(node)
            if is_online:
                online += 1
                console.print(f"  [llx.status.online]{ICON_ONLINE}[/llx.status.online] {name:<20} {host}:{port}")
            else:
                console.print(f"  [llx.status.offline]{ICON_OFFLINE}[/llx.status.offline] {name:<20} {host}:{port}  [llx.dim]unreachable[/llx.dim]")

        total = len(nodes)
        color = "llx.success" if online == total else ("llx.warning" if online > 0 else "llx.error")
        console.print(f"\n[{color}]{online}/{total} nodes online[/{color}]")

    except LlxError as e:
        raise output.fail(e)


@family_app.command("inventory")
def family_inventory(
    server: str = typer.Option(None, "--server", "-s"),
    json_out: bool = typer.Option(False, "--json", "-j"),
    full: bool = typer.Option(False, "--full", help="List every file instead of a sample."),
):
    """Preflight: what a sync sends, what stays behind and why, what is not committed. Sends nothing."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        client = get_client(server)
        data = client.get("/api/interconnector/sync/inventory", full="1" if full else "0")
        report = data if "counts" in data else data.get("data", data)

        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": report})
            return

        counts = report.get("counts", {})
        switch = report.get("switch", {})
        check = report.get("preflight") or {}
        output.print_kv({
            "Install": report.get("root", "?"),
            "Inventory source": report.get("source", "?"),
            f"Repository inventory ({switch.get('key', 'sync_inventory_from_repo')})": "on" if switch.get("on") else "off",
            "A sync sends": (check.get("will_send") or {}).get("count", "?"),
            "Sync paths alone": counts.get("allowlist_sync_today", "?"),
            "Repository tracks": counts.get("repository_tracked", "?"),
            "Preflight": "OK" if check.get("ok") else "warnings",
        }, title="Sync inventory")
        _print_preflight(check)

        sections = [
            (check, "uncommitted_not_sent", "Not committed and outside the sync paths (not sent)"),
            (check, "uncommitted_sent_from_disk", "Not committed, sent from this disk only"),
            (check, "tracked_not_sent", "Tracked files a sync will not send"),
            (report, "missed_today", "Outside the sync paths (sent only with the repository inventory on)"),
            (check, "ignored_sent_from_disk", "Ignored by git, inside the sync paths (sent from this disk)"),
            (report, "synced_today_looks_sensitive", "Inside the sync paths and named like a credential or local notes"),
        ]
        limit = None if full else 25
        for holder, key, title in sections:
            section = holder.get(key) or []
            files = section.get("files", []) if isinstance(section, dict) else section
            count = section.get("count", len(files)) if isinstance(section, dict) else len(files)
            if not count:
                continue
            console.print(f"\n[llx.accent]{title}: {count}[/llx.accent]")
            for item in files[:limit]:
                if isinstance(item, dict):
                    console.print(f"  {item.get('path')}  [llx.dim]({item.get('reason')})[/llx.dim]", markup=True, highlight=False)
                else:
                    console.print(f"  {item}", markup=False, highlight=False)
            if limit and count > limit:
                console.print(f"  [llx.dim]... {count - limit} more (--full)[/llx.dim]")

    except LlxError as e:
        raise output.fail(e)
