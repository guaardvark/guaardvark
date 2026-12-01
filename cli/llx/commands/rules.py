"""Rules/prompts management commands."""

import json
from pathlib import Path
import typer
from llx.client import get_client, LlxError
from llx.global_opts import get_global_json, get_global_server
from llx import output

rules_app = typer.Typer(help="Rules and system prompts management", no_args_is_help=True)

# The levels and types the server's rule import accepts. A rule created with
# any other value is dropped when an export is imported again.
RULE_LEVELS = ("SYSTEM", "PROJECT", "CLIENT", "USER_GLOBAL", "USER_SPECIFIC", "PROMPT", "LEARNED")
RULE_TYPES = ("PROMPT_TEMPLATE", "QA_TEMPLATE", "COMMAND_RULE", "FILTER_RULE", "FORMATTING_RULE",
              "SYSTEM_PROMPT", "OTHER")


@rules_app.command("list")
def rules_list(
    project_id: int = typer.Option(None, "--project", "-p", help="Filter by project ID"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """List all rules."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        client = get_client(server)
        params = {}
        if project_id:
            params["project_id"] = project_id
        data = client.get("/api/rules", **params)
        rules = data if isinstance(data, list) else data.get("data", [])

        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": {"rules": rules}})
            return

        rows = [{
            "id": r.get("id", ""),
            "name": r.get("name", ""),
            "level": r.get("level", ""),
            "type": r.get("type", ""),
            "active": "Yes" if r.get("is_active") else "No",
        } for r in rules]
        output.print_table(rows, columns=["id", "name", "level", "type", "active"], title=f"Rules ({len(rows)})")

    except LlxError as e:
        raise output.fail(e)


@rules_app.command("create")
def rules_create(
    name: str = typer.Argument(..., help="Rule name"),
    content: str = typer.Option(None, "--content", "-c", help="Rule text"),
    file: Path = typer.Option(None, "--file", "-f", help="Read rule text from file", exists=True),
    level: str = typer.Option("USER_GLOBAL", "--level", "-l", help=f"Rule level: {', '.join(RULE_LEVELS)}"),
    rule_type: str = typer.Option("PROMPT_TEMPLATE", "--type", "-t", help=f"Rule type: {', '.join(RULE_TYPES)}"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Create a new rule/prompt."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)

    if file:
        rule_text = file.read_text()
    elif content:
        rule_text = content
    else:
        output.print_error("Provide --content or --file", code="INVALID_ARGUMENT")
        raise typer.Exit(1)

    level, rule_type = level.upper(), rule_type.upper()
    for value, allowed, what in ((level, RULE_LEVELS, "level"), (rule_type, RULE_TYPES, "type")):
        if value not in allowed:
            output.print_error(f"Unknown rule {what} '{value}'. Use one of: {', '.join(allowed)}",
                               code="INVALID_ARGUMENT")
            raise typer.Exit(output.EXIT_USAGE)

    try:
        client = get_client(server)
        data = client.post("/api/rules", json={
            "name": name,
            "rule_text": rule_text,
            "level": level,
            "type": rule_type,
        })
        result = data.get("data", data)
        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": result})
        else:
            output.print_success(f"Created rule: {name} (id: {result.get('id', '?')})")
    except LlxError as e:
        raise output.fail(e)


@rules_app.command("delete")
def rules_delete(
    rule_id: int = typer.Argument(..., help="Rule ID"),
    force: bool = typer.Option(False, "--force", "-f", help="Skip confirmation"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Delete a rule."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    output.confirm_destructive(f"Delete rule {rule_id}?", force)
    try:
        client = get_client(server)
        client.delete(f"/api/rules/{rule_id}")
        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": {"rule_id": rule_id, "deleted": True}})
        else:
            output.print_success(f"Deleted rule {rule_id}")
    except LlxError as e:
        raise output.fail(e)


@rules_app.command("export")
def rules_export(
    file: Path = typer.Option("rules.json", "--file", "-f", help="Output file"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Export all rules to a JSON file."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        client = get_client(server)
        data = client.get("/api/meta/rules/export")
        rules = data.get("rules", data)
        file.write_text(json.dumps(rules, indent=2))
        if json_out or output.is_pipe():
            output.print_json(
                {
                    "status": "success",
                    "data": {"count": len(rules), "output_file": str(file)},
                }
            )
        else:
            output.print_success(f"Exported {len(rules)} rules to {file}")
    except LlxError as e:
        raise output.fail(e)


@rules_app.command("import")
def rules_import(
    file: Path = typer.Argument(..., help="JSON file to import", exists=True),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Import rules from a JSON file."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        rules = json.loads(file.read_text())
    except (OSError, ValueError) as e:
        output.print_error(f"{file} is not a rules export: {e}", code="INVALID_ARGUMENT")
        raise typer.Exit(1)
    try:
        client = get_client(server)
        data = client.post("/api/meta/rules/import", json={"rules": rules})
        created = data.get("created", 0)
        updated = data.get("updated", 0)
        skipped = data.get("skipped", 0)
        if json_out or output.is_pipe():
            output.print_json(
                {
                    "status": "success",
                    "data": {"created": created, "updated": updated, "skipped": skipped},
                }
            )
        else:
            output.print_success(f"Import complete: {created} created, {updated} updated, {skipped} skipped")
    except LlxError as e:
        raise output.fail(e)
