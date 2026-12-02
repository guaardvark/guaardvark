"""`guaardvark report`: write a problem-report zip to attach to a GitHub issue.

The zip holds the version, the platform and the tail of each log with keys,
tokens and the home folder removed (backend/services/problem_report.py). It
is written to disk and its path printed; nothing is sent anywhere.

The running backend builds it when it answers. When it does not, which is
often the problem being reported, the same builder is loaded from the install
and run here.
"""

import importlib.util
from datetime import datetime
from pathlib import Path

import httpx
import typer

from llx import output
from llx.client import LlxError, get_client
from llx.global_opts import get_global_json, get_global_server
from llx.theme import make_console

console = make_console()

REPORT_ROUTE = "/api/meta/diagnostics/report"
# No query string: the link carries nothing about this machine.
ISSUE_URL = "https://github.com/guaardvark/guaardvark/issues/new?template=bug_report.yml"
BUILDER = Path("backend") / "services" / "problem_report.py"


def default_filename(now: datetime | None = None) -> str:
    return f"guaardvark-report-{(now or datetime.now()).strftime('%Y%m%d-%H%M%S')}.zip"


def _from_backend(server: str | None, dest: Path) -> bool:
    """Ask the running backend for the zip. False when it does not answer or
    predates the route; the caller then builds it from the install."""
    try:
        client = get_client(server)
        with client.http.stream("POST", REPORT_ROUTE, timeout=120) as resp:
            if resp.status_code != 200:
                return False
            dest.parent.mkdir(parents=True, exist_ok=True)
            part = dest.with_name(dest.name + ".part")
            try:
                with open(part, "wb") as handle:
                    for chunk in resp.iter_bytes(1 << 16):
                        handle.write(chunk)
                part.replace(dest)
            finally:
                part.unlink(missing_ok=True)
        return True
    except (httpx.HTTPError, LlxError, OSError):
        return False


def _from_install(root: Path, dest: Path) -> None:
    spec = importlib.util.spec_from_file_location("guaardvark_problem_report", root / BUILDER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.build_report(dest, root)


def report(
    out: Path = typer.Option(None, "--output", "-o", help="Where to write the zip (a file or a folder)"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Write a problem-report zip for a GitHub issue. Nothing is sent."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)

    dest = Path(out).expanduser() if out else Path.cwd()
    if dest.is_dir() or not dest.suffix:
        dest = dest / default_filename()
    dest = dest.resolve()

    source = "backend"
    if not _from_backend(server, dest):
        from llx.config import install_root

        root = install_root(server)
        if root is None or not (Path(root) / BUILDER).is_file():
            output.print_error(
                "Guaardvark is not answering, and no install was found to read logs from. "
                "Run this from the Guaardvark folder, or set GUAARDVARK_ROOT.",
                code="REPORT_UNAVAILABLE",
            )
            raise typer.Exit(output.EXIT_UNREACHABLE)
        source = "install"
        try:
            _from_install(Path(root), dest)
        except Exception as e:  # noqa: BLE001 - say what failed; a report must not crash
            output.print_error(f"The report could not be built: {e}", code="REPORT_FAILED")
            raise typer.Exit(output.EXIT_ERROR)

    if json_out or output.is_pipe():
        output.print_json({"status": "success", "data": {
            "path": str(dest), "source": source, "issue_url": ISSUE_URL, "sent": False}})
        return
    output.print_success(f"Report written: {dest}")
    console.print("Nothing was sent. To report the problem:")
    console.print("  1. Open the zip and read the logs; they can name your files or quote a prompt.")
    console.print(f"  2. Open an issue: {ISSUE_URL}")
    console.print("  3. Say what you did and what happened, and attach the zip.")
