"""Website management commands — list, create, info, delete, scrape."""

import typer
from llx.client import get_client, LlxError
from llx.global_opts import get_global_json, get_global_server
from llx import output

websites_app = typer.Typer(help="Website management", no_args_is_help=True)


@websites_app.command("list")
def websites_list(
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """List all websites."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        api_client = get_client(server)
        data = api_client.get("/api/websites/")
        sites = data if isinstance(data, list) else data.get("data", data.get("websites", []))
        if not isinstance(sites, list):
            sites = []

        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": {"websites": sites}})
            return

        rows = [{
            "id": s.get("id", ""),
            "url": s.get("url", ""),
            "status": s.get("status") or "",
            "documents": s.get("document_count") or 0,
            "last crawled": (s.get("last_crawled") or "never").replace("T", " ")[:16],
        } for s in sites]
        output.print_table(rows, columns=["id", "url", "status", "documents", "last crawled"],
                           title=f"Websites ({len(rows)})")

    except LlxError as e:
        raise output.fail(e)


@websites_app.command("create")
def websites_create(
    url: str = typer.Argument(..., help="Website URL"),
    legacy_url: str = typer.Argument(None, hidden=True),
    client_id: int = typer.Option(None, "--client", "-c", help="Client ID"),
    project_id: int = typer.Option(..., "--project", "-p", help="Project the website belongs to (see: guaardvark projects list)"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Create a new website entry."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        # The older form was `create NAME URL`; a website has no name, so the
        # URL is whichever argument came last.
        url = legacy_url or url
        api_client = get_client(server)
        body = {"url": url, "project_id": project_id}
        if client_id:
            body["client_id"] = client_id
        data = api_client.post("/api/websites/", json=body)
        result = data.get("data", data) if isinstance(data, dict) else data

        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": result})
        else:
            output.print_success(f"Created website: {url} (id: {result.get('id', '?')})")

    except LlxError as e:
        raise output.fail(e)


@websites_app.command("info")
def websites_info(
    website_id: int = typer.Argument(..., help="Website ID"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Show website details."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        api_client = get_client(server)
        data = api_client.get(f"/api/websites/{website_id}")
        result = data.get("data", data) if isinstance(data, dict) else data

        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": result})
        else:
            output.print_kv({
                "ID": result.get("id", ""),
                "URL": result.get("url", ""),
                "Status": result.get("status") or "—",
                "Documents": result.get("document_count") or 0,
                "Last crawled": (result.get("last_crawled") or "never").replace("T", " ")[:16],
                "Project": (result.get("project") or {}).get("name", "—"),
                "Client": (result.get("client") or {}).get("name", "—"),
            }, title="Website Details")

    except LlxError as e:
        raise output.fail(e)


@websites_app.command("scrape")
def websites_scrape(
    website_id: int = typer.Argument(..., help="Website ID to scrape"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Trigger a scrape of the website."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        api_client = get_client(server)
        data = api_client.post(f"/api/websites/{website_id}/scrape", json={})
        result = data.get("data", data) if isinstance(data, dict) else data

        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": result})
        else:
            msg = result.get("message", f"Scrape started for website {website_id}")
            output.print_success(msg)

    except LlxError as e:
        raise output.fail(e)


@websites_app.command("delete")
def websites_delete(
    website_id: int = typer.Argument(..., help="Website ID"),
    force: bool = typer.Option(False, "--force", "-f", help="Skip confirmation"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Delete a website."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    output.confirm_destructive(f"Delete website {website_id}?", force)
    try:
        api_client = get_client(server)
        api_client.delete(f"/api/websites/{website_id}")
        if json_out or output.is_pipe():
            output.print_json(
                {"status": "success", "data": {"website_id": website_id, "deleted": True}}
            )
        else:
            output.print_success(f"Deleted website {website_id}")
    except LlxError as e:
        raise output.fail(e)
