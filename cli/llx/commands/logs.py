"""Live log viewer — tail, search, and filter across services."""

import os
import time
import re
import typer
from rich.text import Text

from llx.global_opts import get_global_json
from llx.theme import make_console
from llx import output

console = make_console()
logs_app = typer.Typer(help="Log viewing and analysis", no_args_is_help=True)


def _log_dir() -> str:
    """Where start.sh writes logs: GUAARDVARK_LOG_DIR, else logs/ in the install."""
    explicit = os.environ.get("GUAARDVARK_LOG_DIR")
    if explicit:
        return explicit
    from llx.config import install_root

    root = install_root()
    return os.path.join(str(root), "logs") if root else "logs"

SERVICE_LOGS = {
    "backend": "backend.log",
    "celery": "celery.log",
    "frontend": "frontend.log",
    "startup": "backend_startup.log",
    "setup": "setup.log",
}


def _find_log(service: str) -> str | None:
    filename = SERVICE_LOGS.get(service, f"{service}.log")
    path = os.path.join(_log_dir(), filename)
    return path if os.path.isfile(path) else None


def _colorize_line(line: str) -> Text:
    """Apply color coding based on log level."""
    text = Text(line.rstrip())
    lower = line.lower()
    if "error" in lower or "exception" in lower or "traceback" in lower:
        text.stylize("bold red")
    elif "warning" in lower or "warn" in lower:
        text.stylize("yellow")
    elif "info" in lower:
        text.stylize("dim")
    elif "debug" in lower:
        text.stylize("dim italic")
    return text


@logs_app.command("tail")
def logs_tail(
    service: str = typer.Argument("backend", help="Service to tail (backend, celery, frontend, startup, setup)"),
    lines: int = typer.Option(50, "--lines", "-n", help="Number of lines to show"),
    follow: bool = typer.Option(False, "--follow", "-f", help="Follow log output (like tail -f)"),
    filter_str: str = typer.Option(None, "--filter", help="Show only lines matching this string"),
):
    """Tail a service log with color-coded output."""
    log_path = _find_log(service)
    if not log_path:
        if service in SERVICE_LOGS:
            output.print_error(f"No {service} log yet in {_log_dir()}. It appears once that service has run.",
                               code="NOT_FOUND")
        else:
            output.print_error(f"Unknown service '{service}'. Use one of: {', '.join(SERVICE_LOGS)}",
                               code="USAGE")
        raise typer.Exit(output.EXIT_NOT_FOUND if service in SERVICE_LOGS else output.EXIT_USAGE)

    # A pipe gets the log lines and nothing else.
    plain = output.is_pipe()
    emit = (lambda line: print(line.rstrip("\n"), flush=True)) if plain else \
        (lambda line: console.print(_colorize_line(line), soft_wrap=True))
    if not plain:
        console.print(f"[llx.accent]{service}[/llx.accent] [llx.dim]{log_path}[/llx.dim]\n")

    try:
        with open(log_path, "r", errors="replace") as f:
            all_lines = f.readlines()
            tail_lines = all_lines[-lines:] if lines > 0 else []

            for line in tail_lines:
                if filter_str and filter_str.lower() not in line.lower():
                    continue
                emit(line)

            if not follow:
                return

            # Follow mode
            if not plain:
                console.print(f"\n[llx.dim]--- Following {service} log (Ctrl+C to stop) ---[/llx.dim]\n")
            while True:
                line = f.readline()
                if line:
                    if filter_str and filter_str.lower() not in line.lower():
                        continue
                    emit(line)
                else:
                    time.sleep(0.3)

    except KeyboardInterrupt:
        if not plain:
            console.print("\n[llx.dim]Stopped.[/llx.dim]")
    except FileNotFoundError:
        output.print_error(f"Log file not found: {log_path}")
        raise typer.Exit(1)


@logs_app.command("search")
def logs_search(
    pattern: str = typer.Argument(help="Search pattern (regex supported)"),
    service: str = typer.Option(None, "--service", "-s", help="Limit to one service"),
    lines: int = typer.Option(5, "--context", "-C", help="Context lines around matches"),
    max_results: int = typer.Option(20, "--max", "-m", help="Maximum results to show"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Search across all service logs with regex support."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)

    if service and service not in SERVICE_LOGS:
        output.print_error(f"Unknown service '{service}'. Use one of: {', '.join(SERVICE_LOGS)}", code="USAGE")
        raise typer.Exit(output.EXIT_USAGE)
    services = {service: SERVICE_LOGS[service]} if service else SERVICE_LOGS
    results = []

    try:
        regex = re.compile(pattern, re.IGNORECASE)
    except re.error as e:
        output.print_error(f"Invalid regex: {e}")
        raise typer.Exit(1)

    for svc, filename in services.items():
        path = os.path.join(_log_dir(), filename)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", errors="replace") as f:
                file_lines = f.readlines()
            for i, line in enumerate(file_lines):
                if regex.search(line):
                    context_start = max(0, i - lines)
                    context_end = min(len(file_lines), i + lines + 1)
                    results.append({
                        "service": svc,
                        "line_number": i + 1,
                        "match": line.rstrip(),
                        "context": [l.rstrip() for l in file_lines[context_start:context_end]],
                    })
                    if len(results) >= max_results:
                        break
        except Exception:
            continue
        if len(results) >= max_results:
            break

    if json_out or output.is_pipe():
        output.print_json({"status": "success", "data": {"pattern": pattern, "matches": results}})
        return

    if not results:
        console.print(f"[llx.dim]No matches for '{pattern}'[/llx.dim]")
        return

    console.print(f"[llx.accent]Found {len(results)} match(es) for[/llx.accent] [bold]{pattern}[/bold]\n")
    for r in results:
        console.print(f"[llx.brand]{r['service']}[/llx.brand]:[llx.dim]{r['line_number']}[/llx.dim]")
        for ctx_line in r["context"]:
            if regex.search(ctx_line):
                console.print(f"  [bold red]> {ctx_line}[/bold red]")
            else:
                console.print(f"  [llx.dim]  {ctx_line}[/llx.dim]")
        console.print()


@logs_app.command("stats")
def logs_stats(
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Show error/warning counts across all service logs."""
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)

    stats = {}
    for svc, filename in SERVICE_LOGS.items():
        path = os.path.join(_log_dir(), filename)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", errors="replace") as f:
                content = f.read()
            size = os.path.getsize(path)
            errors = len(re.findall(r'\bERROR\b', content, re.IGNORECASE))
            warnings = len(re.findall(r'\bWARNING\b', content, re.IGNORECASE))
            total_lines = content.count("\n")
            stats[svc] = {
                "lines": total_lines,
                "errors": errors,
                "warnings": warnings,
                "size_mb": round(size / (1024 * 1024), 1),
            }
        except Exception:
            continue

    if json_out or output.is_pipe():
        output.print_json({"status": "success", "data": {"services": stats}})
        return

    if not stats:
        console.print("[llx.dim]No log files found.[/llx.dim]")
        return

    rows = []
    for svc, s in stats.items():
        err_str = f"[red]{s['errors']}[/red]" if s["errors"] > 0 else "[llx.dim]0[/llx.dim]"
        warn_str = f"[yellow]{s['warnings']}[/yellow]" if s["warnings"] > 0 else "[llx.dim]0[/llx.dim]"
        rows.append({
            "Service": svc,
            "Lines": str(s["lines"]),
            "Errors": err_str,
            "Warnings": warn_str,
            "Size": f"{s['size_mb']} MB",
        })

    from llx.theme import make_table
    table = make_table(title="Log Statistics")
    table.add_column("Service", style="llx.accent")
    table.add_column("Lines", justify="right")
    table.add_column("Errors", justify="right")
    table.add_column("Warnings", justify="right")
    table.add_column("Size", justify="right")
    for r in rows:
        table.add_row(r["Service"], r["Lines"], r["Errors"], r["Warnings"], r["Size"])
    console.print(table)
