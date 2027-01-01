import sys
from pathlib import Path

import typer
from typer.core import TyperGroup

from llx import __version__
from llx import output
from llx.global_opts import get_global_json, set_global_opts
from llx.commands.system import health, status, doctor, start, stop, init as setup_wizard, models_app
from llx.commands.chat import chat
from llx.commands.update import update
from llx.commands.report import report as report_command
from llx.commands.search import search
from llx.commands.dashboard import dashboard
from llx.commands.files import files_app
from llx.commands.projects import projects_app
from llx.commands.rules import rules_app
from llx.commands.agents import agents_app
from llx.commands.generate import generate_app
from llx.commands.jobs import jobs_app
from llx.commands.settings import settings_app
from llx.commands.index import index_app
from llx.commands.backup import backup_app
from llx.commands.family import family_app
from llx.commands.logs import logs_app
from llx.commands.rag import rag_app
from llx.commands.clients import clients_app
from llx.commands.websites import websites_app
from llx.commands.tasks import tasks_app
from llx.commands.images import images_app
from llx.commands.play import play
from llx.commands.videos import videos_app
from llx.commands.music_video import music_video_app
from llx.commands.style import style_app
from llx.commands.film_crew import film_crew_app
from llx.commands.varkvid import varkvid_app
from llx.commands.long_take import long_take_app
from llx.commands.bridge import bridge_app
from llx.commands.gif import gif
from llx.commands.launch import launch
from llx.commands.quality import quality_app
from llx.commands.outreach import outreach_app
from llx.commands.recipes import recipes_app
from llx.commands.plugins import plugins_app
from llx.commands.extensions import extensions_app
from llx.commands.gpu import gpu_app
from llx.commands.mcp import mcp_app
from llx.commands.audio import audio_app
from llx.commands.swarm import swarm_app
from llx.commands.lessons import lessons_app

# Help-screen sections, in the order the help screen shows them.
_CHAT = "Chat"
_CREATE = "Create"
_KNOWLEDGE = "Knowledge"
_AGENTS = "Agents and automation"
_SYSTEM = "System"
_PANEL_ORDER = (_CHAT, _CREATE, _KNOWLEDGE, _AGENTS, _SYSTEM)


class _SectionedGroup(TyperGroup):
    """Lists commands section by section, so the help panels come out in
    _PANEL_ORDER rather than in the order the commands happen to be registered."""

    def list_commands(self, ctx):
        def rank(name: str) -> int:
            panel = getattr(self.commands[name], "rich_help_panel", None)
            return _PANEL_ORDER.index(panel) if panel in _PANEL_ORDER else len(_PANEL_ORDER)

        return sorted(self.commands, key=rank)


app = typer.Typer(
    name="guaardvark",
    cls=_SectionedGroup,
    help="[#a29bfe]Guaardvark CLI[/#a29bfe] — chat, search, manage files, and more from the terminal.",
    no_args_is_help=False,
    rich_markup_mode="rich",
)

# Top-level analyze and init for headless / natural use (e.g. guaardvark analyze /path )
# These delegate to the REPL logic but run non-interactively when --non-interactive or no REPL needed.
def _headless_router():
    from llx.slash import SlashRouter
    from llx.working_memory import empty_working_memory
    state = {"server": None, "session_id": "headless", "cwd": None, "working_memory": empty_working_memory()}
    return SlashRouter(state)


def _run_analyze(
    project: str = typer.Argument(None, help="Folder to analyze (default: the current one)"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Report what was found and written as JSON"),
):
    """Analyze a project folder: languages, structure, entry points.

    Writes GUAARDVARK.md into the folder when it has none; an existing one is
    never overwritten (guaardvark init --force rewrites it)."""
    router = _headless_router()
    if not (json_out or get_global_json()):
        if project and not Path(project).expanduser().is_dir():
            output.print_error(f"Not a folder: {project}", code="PATH_NOT_FOUND")
            raise typer.Exit(output.EXIT_NOT_FOUND)
        router.dispatch_parsed("analyze", [project] if project else [])
        return
    output.set_json_mode(True)
    target = project or "."
    if not Path(target).expanduser().is_dir():
        output.print_json({"status": "error", "error": {
            "code": "PATH_NOT_FOUND", "message": f"Not a folder: {target}"}})
        raise typer.Exit(1)
    try:
        report = router.analyze_project(str(Path(target).expanduser()))
    except Exception as e:
        output.print_json({"status": "error", "error": {"code": "ANALYZE_FAILED", "message": str(e)}})
        raise typer.Exit(1)
    output.print_json({"status": "success", "data": report})

app.command("analyze", rich_help_panel=_CHAT)(_run_analyze)

def _run_init(
    force: bool = typer.Option(False, "--force", help="Overwrite an existing GUAARDVARK.md"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Report what was written as JSON"),
):
    """Scan this project and write GUAARDVARK.md, the instructions chat and /suggest follow."""
    router = _headless_router()
    if not (json_out or get_global_json()):
        router.dispatch_parsed("init", ["--force"] if force else [])
        return
    output.set_json_mode(True)
    try:
        result = router.init_project(force)
    except Exception as e:
        output.print_json({"status": "error", "error": {"code": "INIT_FAILED", "message": str(e)}})
        raise typer.Exit(1)
    output.print_json({"status": "success", "data": {**result, "written": result.get("status") == "created"}})

app.command("init", rich_help_panel=_CHAT)(_run_init)


def _maybe_bootstrap_backend() -> None:
    """Start the real backend when offline (skip in explicit lite launch mode)."""
    try:
        from llx.launch_config import _config_path, load_launch_config

        if _config_path().exists() and load_launch_config().get("mode") == "lite":
            return
    except Exception:
        pass

    try:
        from llx.backend_bootstrap import ensure_backend_running, is_backend_healthy
        from llx.config import get_server_url
        from llx.theme import make_console

        server = get_server_url()
        if is_backend_healthy(server):
            return
        ensure_backend_running(make_console())
    except Exception as e:
        console = None
        try:
            from llx.theme import make_console
            console = make_console()
        except Exception:
            pass
        if console:
            console.print(f"[llx.warning]Could not auto-start backend: {e}[/llx.warning]")
            # A Docker install's message already says how to start it.
            if "start-docker.sh" not in str(e):
                console.print("[llx.dim]Try: guaardvark start or ./start.sh[/llx.dim]")


app.command("health", rich_help_panel=_SYSTEM)(health)
app.command("status", rich_help_panel=_SYSTEM)(status)
# app.command("init")(init)  # overridden by project init below for GUAARDVARK/agentic use
app.command("doctor", rich_help_panel=_SYSTEM)(doctor)
app.command("start", rich_help_panel=_SYSTEM)(start)
app.command("stop", rich_help_panel=_SYSTEM)(stop)
app.command("update", rich_help_panel=_SYSTEM)(update)
app.command("report", rich_help_panel=_SYSTEM)(report_command)
app.command("chat", rich_help_panel=_CHAT)(chat)
app.command("search", rich_help_panel=_CHAT)(search)
app.command("dashboard", rich_help_panel=_SYSTEM)(dashboard)
app.command("launch", rich_help_panel=_SYSTEM)(launch)


def ask(
    message: str = typer.Argument(..., help="Natural language message to send to chat"),
    server: str | None = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
    no_rag: bool = typer.Option(False, "--no-rag", help="Answer without searching your documents"),
    stream: bool = typer.Option(False, "--stream", help="Stream the reply live through the agent path, where tools and web search are available"),
):
    """Ask one question and print the answer. `guaardvark "a question"` is the same."""
    from llx.global_opts import get_global_json as _gj, get_global_server as _gs

    chat(
        message=message,
        server=server or _gs(),
        json_out=json_out or _gj(),
        no_rag=no_rag,
        stream=stream,
        resume=False,
        session=None,
        list_sessions=False,
        export=False,
        output_file=None,
        project=None,
    )


app.command("ask", rich_help_panel=_CHAT)(ask)
app.command("setup", rich_help_panel=_SYSTEM)(setup_wizard)

app.add_typer(models_app, name="models", rich_help_panel=_SYSTEM)
app.add_typer(files_app, name="files", rich_help_panel=_KNOWLEDGE)
app.add_typer(projects_app, name="projects", rich_help_panel=_KNOWLEDGE)
app.add_typer(rules_app, name="rules", rich_help_panel=_KNOWLEDGE)
app.add_typer(agents_app, name="agents", rich_help_panel=_AGENTS)
app.add_typer(generate_app, name="generate", rich_help_panel=_CREATE)
app.add_typer(jobs_app, name="jobs", rich_help_panel=_AGENTS)
app.add_typer(settings_app, name="settings", rich_help_panel=_SYSTEM)
app.add_typer(index_app, name="index", rich_help_panel=_KNOWLEDGE)
app.add_typer(backup_app, name="backup", rich_help_panel=_SYSTEM)
app.add_typer(family_app, name="family", rich_help_panel=_SYSTEM)
app.add_typer(logs_app, name="logs", rich_help_panel=_SYSTEM)
app.add_typer(rag_app, name="rag", rich_help_panel=_KNOWLEDGE)
app.add_typer(clients_app, name="clients", rich_help_panel=_KNOWLEDGE)
app.add_typer(websites_app, name="websites", rich_help_panel=_KNOWLEDGE)
app.add_typer(tasks_app, name="tasks", rich_help_panel=_AGENTS)
app.add_typer(images_app, name="images", rich_help_panel=_CREATE)
app.add_typer(videos_app, name="videos", rich_help_panel=_CREATE)
app.command("play", rich_help_panel=_CREATE)(play)
app.add_typer(music_video_app, name="music-video", rich_help_panel=_CREATE)
app.add_typer(style_app, name="style", rich_help_panel=_CREATE)
app.add_typer(film_crew_app, name="film-crew", rich_help_panel=_CREATE)
app.add_typer(varkvid_app, name="varkvid", rich_help_panel=_CREATE)
app.add_typer(long_take_app, name="long-take", rich_help_panel=_CREATE)
app.add_typer(bridge_app, name="bridge", rich_help_panel=_CREATE)
app.command("gif", rich_help_panel=_CREATE)(gif)
app.add_typer(quality_app, name="quality", rich_help_panel=_SYSTEM)
app.add_typer(outreach_app, name="outreach", rich_help_panel=_AGENTS)
app.add_typer(recipes_app, name="recipes", rich_help_panel=_KNOWLEDGE)
app.add_typer(plugins_app, name="plugins", rich_help_panel=_SYSTEM)
app.add_typer(extensions_app, name="extensions", rich_help_panel=_SYSTEM)
app.add_typer(gpu_app, name="gpu", rich_help_panel=_SYSTEM)
app.add_typer(mcp_app, name="mcp", rich_help_panel=_AGENTS)
app.add_typer(audio_app, name="audio", rich_help_panel=_CREATE)
app.add_typer(swarm_app, name="swarm", rich_help_panel=_AGENTS)
app.add_typer(lessons_app, name="lessons", rich_help_panel=_KNOWLEDGE)


def completion(
    shell: str = typer.Argument("bash", help="bash, zsh, or fish"),
):
    """Print a shell completion script for guaardvark."""
    from click.shell_completion import get_completion_class
    from typer.main import get_command

    cls = get_completion_class(shell)
    if cls is None:
        output.print_error(f"Unsupported shell: {shell} (try bash, zsh, or fish)")
        raise typer.Exit(1)
    click_cmd = get_command(app)
    script = cls(click_cmd, {}, "guaardvark", "_GUAARDVARK_COMPLETE").source()
    print(script)


app.command("completion", rich_help_panel=_SYSTEM)(completion)


def version_callback(value: bool):
    if value:
        print(f"guaardvark {__version__}")
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(False, "--version", "-v", callback=version_callback, is_eager=True,
                                 help="Print the version and exit"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON (for scripting)"),
    server: str | None = typer.Option(None, "--server", "-s", help="Override server URL"),
    timeout: float | None = typer.Option(None, "--timeout", "-t", help="Request timeout in seconds"),
    theme: str | None = typer.Option(None, "--theme", help="Color theme (default, teal, musk, hacker, vader, guaardvark, blacktie, day, auto)"),
    verbose: bool = typer.Option(False, "--verbose", "-V", help="Show each step chat takes while it works"),
    quiet: bool = typer.Option(False, "--quiet", "-q", help="Results and errors only: no confirmations or tips"),
    non_interactive: bool = typer.Option(
        False,
        "--non-interactive",
        help="Do not start REPL when no command is provided",
    ),
):
    set_global_opts(server=server, json_out=json_out, timeout=timeout, verbose=verbose, quiet=quiet)
    # --server given to the subcommand instead of the root also skips the note.
    server_flag = any(a == "--server" or a.startswith("--server=") for a in sys.argv[1:])
    if not server and not server_flag and not quiet and not ctx.resilient_parsing:
        # On stderr, so --json output on stdout stays parseable.
        try:
            from llx.config import server_choice_note

            note = server_choice_note()
        except Exception:
            note = None
        if note:
            typer.echo(note, err=True)
    if theme:
        from llx.theme import set_active_theme, THEMES, _VIRTUAL_THEMES
        if not set_active_theme(theme):
            names = ", ".join(sorted(set(THEMES) | set(_VIRTUAL_THEMES)))
            typer.echo(f"Unknown theme '{theme}'. Choose one of: {names}", err=True)
            raise typer.Exit(2)
        output.refresh_theme()

    if ctx.invoked_subcommand is None:
        if non_interactive:
            if json_out:
                output.print_json(
                    {
                        "status": "error",
                        "error": {
                            "code": "NO_COMMAND_PROVIDED",
                            "message": "No command provided in non-interactive mode.",
                            "hint": "Pass a command or remove --non-interactive.",
                        },
                    }
                )
            else:
                typer.echo("No command provided in non-interactive mode. Use --help for usage.", err=True)
            raise typer.Exit(2)

        _maybe_bootstrap_backend()
        from llx.repl import launch_repl
        launch_repl()


# Root options that take a value, so the word after one is not read as the command.
_VALUE_OPTIONS = frozenset({"-s", "--server", "-t", "--timeout", "--theme"})


def _route_bare_question(argv: list[str]) -> list[str]:
    """`guaardvark "why is the sky blue"` is `guaardvark ask "..."`.

    Only a first word that holds a space and names no command is taken for a
    question: a single unknown word is still an error, so a mistyped command
    ("fiels list") gets its "Did you mean" instead of being sent to the model.
    """
    from typer.main import get_command

    commands = set(get_command(app).commands)
    i = 0
    while i < len(argv):
        word = argv[i]
        if word == "--":
            return argv
        if word.startswith("-"):
            i += 2 if (word in _VALUE_OPTIONS and "=" not in word) else 1
            continue
        if word not in commands and any(ch.isspace() for ch in word.strip()):
            return argv[:i] + ["ask"] + argv[i:]
        return argv
    return argv


def run():
    app(args=_route_bare_question(sys.argv[1:]))


if __name__ == "__main__":
    run()
