"""Agent management commands."""

import typer
from llx.client import get_client, long_request_timeout, LlxError
from llx.global_opts import get_global_json, get_global_server
from llx import output
from pathlib import Path

agents_app = typer.Typer(help="Agent configuration and info", no_args_is_help=True)


@agents_app.command("list")
def agents_list(
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """List all configured agents."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        client = get_client(server)
        data = client.get("/api/agents")
        agents = data.get("agents", [])

        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": {"agents": agents}})
            return

        rows = [{
            "id": a.get("id", ""),
            "name": a.get("name", ""),
            "enabled": "Yes" if a.get("enabled") else "No",
            "tools": str(len(a.get("tools", []))),
        } for a in agents]
        output.print_table(rows, columns=["id", "name", "enabled", "tools"], title=f"Agents ({len(rows)})")

    except LlxError as e:
        raise output.fail(e)


@agents_app.command("info")
def agents_info(
    agent_id: str = typer.Argument(..., help="Agent ID"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Show agent details and available tools."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    try:
        client = get_client(server)
        data = client.get(f"/api/agents/{agent_id}")
        agent = data.get("agent", data)
        tools = (agent.get("tools_detail") if isinstance(agent, dict) else None) or data.get("tools_detail", [])

        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": data})
            return

        output.print_kv({
            "ID": agent.get("id", ""),
            "Name": agent.get("name", ""),
            "Enabled": str(agent.get("enabled", False)),
            "Description": agent.get("description", "—"),
            "Max iterations": str(agent.get("max_iterations", "—")),
        }, title="Agent")

        if tools:
            rows = [{"name": t.get("name", ""), "description": t.get("description", "")} for t in tools]
            output.print_table(rows, columns=["name", "description"], title="Tools")

    except LlxError as e:
        raise output.fail(e)


@agents_app.command("run")
def run_agent(
    prompt: str = typer.Argument(..., help="Message/prompt to send to the agent"),
    agent_id: str = typer.Option(None, "--agent", "-a", help="Agent ID (auto-matched if omitted)"),
    max_iterations: int = typer.Option(None, "--max-iter", "-n", hidden=True),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Execute an agent with a prompt. Auto-selects best agent if --agent is omitted."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)
    if max_iterations is not None:
        # The step limit belongs to the agent; a run cannot override it.
        output.print_warning("--max-iter has no effect on a run. Set the agent's limit with: "
                             "guaardvark agents update <agent> --max-iter N")
    body = {"agent_id": agent_id, "message": prompt}

    try:
        client = get_client(server)
        console = output._out

        if not json_out and not output.is_pipe():
            from rich.live import Live
            from rich.spinner import Spinner
            with Live(Spinner("dots", text="[llx.dim]Agent working...[/llx.dim]"), console=console, transient=True):
                data = client.post("/api/agents/execute", json=body, timeout=long_request_timeout("agent_run"))
        else:
            data = client.post("/api/agents/execute", json=body, timeout=long_request_timeout("agent_run"))

        result = data.get("result", data)
        # A run that gave up still answers 200; its own success flag says so.
        failed = isinstance(result, dict) and result.get("success") is False
        if json_out or output.is_pipe():
            output.print_json({"status": "error" if failed else "success", "data": data})
            if failed:
                raise typer.Exit(output.EXIT_JOB_FAILED)
            return
        if failed:
            output.print_error(result.get("error") or "The agent stopped without an answer.", code="AGENT_FAILED")
            if result.get("final_answer"):
                console.print(result["final_answer"])
            raise typer.Exit(output.EXIT_JOB_FAILED)

        agent_used = data.get("agent_used", agent_id or "auto")
        answer = result.get("final_answer", "") if isinstance(result, dict) else str(result)
        iterations = result.get("iterations", "?") if isinstance(result, dict) else "?"
        steps = result.get("steps", []) if isinstance(result, dict) else []

        from rich.markdown import Markdown
        console.print(f"\n[llx.accent]Agent:[/llx.accent] {agent_used}  [llx.dim]|[/llx.dim]  [llx.accent]Iterations:[/llx.accent] {iterations}")
        if steps:
            tool_calls = sum(len(s.get("tool_calls", [])) for s in steps)
            console.print(f"[llx.accent]Tool calls:[/llx.accent] {tool_calls}")
        console.print()
        console.print(Markdown(answer))
        console.print()

    except LlxError as e:
        raise output.fail(e)


@agents_app.command("update")
def update_agent(
    agent_id: str = typer.Argument(..., help="Agent ID to update"),
    enabled: bool = typer.Option(None, "--enabled/--disabled", help="Enable or disable agent"),
    max_iterations: int = typer.Option(None, "--max-iter", "-n", help="Max iterations"),
    prompt_file: Path = typer.Option(None, "--prompt-file", "-f", help="System prompt from file"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Update an agent's configuration."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)

    payload = {}
    if enabled is not None:
        payload["enabled"] = enabled
    if max_iterations is not None:
        payload["max_iterations"] = max_iterations
    if prompt_file:
        payload["system_prompt"] = prompt_file.read_text(encoding="utf-8")

    if not payload:
        output.print_error(
            "No updates specified. Use --enabled, --max-iter, or --prompt-file.",
            code="INVALID_ARGUMENT",
        )
        raise typer.Exit(1)

    try:
        client = get_client(server)
        data = client._request("PATCH", f"/api/agents/{agent_id}", json=payload)

        if json_out or output.is_pipe():
            output.print_json({"status": "success", "data": data})
        else:
            output.print_success(f"Agent '{agent_id}' updated")

    except LlxError as e:
        raise output.fail(e)
