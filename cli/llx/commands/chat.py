"""Chat command — conversation with the LLM."""

import os
import sys
import uuid
import time
from pathlib import Path

import typer
from rich.markdown import Markdown

from llx.client import get_client, LlxError, long_request_timeout
from llx.config import save_session, get_last_session_id, load_sessions
from llx.global_opts import get_global_json, get_global_server
from llx.theme import make_console
from llx.working import working
from llx import output

console = make_console()


def _stdin_has_data(wait_s: float = 0.2) -> bool:
    """True when stdin has data or has ended; False when it is open and silent."""
    import select

    try:
        return bool(select.select([sys.stdin], [], [], wait_s)[0])
    except (OSError, ValueError):
        # Not selectable, as under pytest's captured stdin: nothing to wait on.
        return False


def chat(
    message: str = typer.Argument(None, help="Message to send"),
    resume: bool = typer.Option(False, "--resume", "-r", help="Continue last conversation"),
    session: str = typer.Option(None, "--session", help="Resume a specific session ID"),
    list_sessions: bool = typer.Option(False, "--list", "-l", help="List recent chat sessions"),
    export: bool = typer.Option(False, "--export", "-e", help="Export conversation to markdown (requires --session or --resume)"),
    output_file: Path | None = typer.Option(None, "--output", "-o", help="Write export to file (default: stdout)"),
    project: int = typer.Option(None, "--project", "-p", help="Scope RAG context to a project ID"),
    no_rag: bool = typer.Option(False, "--no-rag", help="Disable RAG context"),
    stream: bool = typer.Option(False, "--stream", help="Stream the reply live through the agent path, where tools and web search are available"),
    server: str = typer.Option(None, "--server", "-s", help="Override server URL"),
    json_out: bool = typer.Option(False, "--json", "-j", help="Output as JSON"),
):
    """Chat with the LLM. Supports piped input and session management."""
    server = server or get_global_server()
    json_out = json_out or get_global_json()
    output.set_json_mode(json_out)

    # List sessions
    if list_sessions:
        sessions = load_sessions()
        if not sessions:
            output.print_warning("No chat sessions found.")
            return
        rows = [{"id": s["id"][:8] + "...", "full_id": s["id"], "preview": s["preview"]} for s in sessions]
        output.print_table(rows, columns=["id", "preview"], title="Recent Sessions")
        return

    # Export conversation
    if export:
        export_session_id = session or get_last_session_id()
        if not export_session_id:
            output.print_error("Export requires --session ID or --resume (no previous session).")
            raise typer.Exit(1)
        _chat_export(export_session_id, server, output_file, json_out)
        return

    # Determine session ID
    if session:
        session_id = session
    elif resume:
        session_id = get_last_session_id()
        if not session_id:
            output.print_error("No previous session to resume.")
            raise typer.Exit(1)
    else:
        session_id = str(uuid.uuid4())

    # Read piped input. An agent or service often runs this with stdin left open and
    # nothing coming, so a message on the command line never waits on it.
    piped_input = ""
    if not sys.stdin.isatty() and (not message or _stdin_has_data()):
        piped_input = sys.stdin.read()

    # Build final message
    from llx.utils import parse_file_mentions
    
    if piped_input and message:
        full_message = f"{message}\n\n---\n{piped_input}"
    elif piped_input:
        full_message = piped_input
    elif message:
        full_message = message
    else:
        output.print_error("No message provided. Usage: guaardvark chat \"your message\"")
        raise typer.Exit(1)

    full_message = parse_file_mentions(full_message)

    # Headless project analysis support: detect leading absolute path in message
    # (for "guaardvark --non-interactive chat '/path' analyze this project")
    # Set project context so backend gets project_root for GUAARDVARK.md etc.
    project_root = None
    import re
    from pathlib import Path
    from llx.utils import populate_project_context, find_project_root
    from llx.working_memory import empty_working_memory
    path_match = re.match(r"^['\"]?(\/[^\s'\"]+)['\"]?\s*(.*)$", full_message)
    if path_match:
        candidate = path_match.group(1)
        if Path(candidate).is_dir():
            try:
                os.chdir(Path(candidate).expanduser().resolve())
            except:
                pass
            # The sentence stays whole ("/tmp is full, what can go?"); only a
            # bare path becomes a request.
            if not path_match.group(2).strip():
                full_message = "analyze this project"
            project_root = str(find_project_root())
            # Populate for local context if needed
            try:
                mem = empty_working_memory()
                populate_project_context(mem, Path(project_root))
            except:
                pass

    if stream:
        _chat_streaming(session_id, full_message, no_rag, server, json_out, project_id=project, project_root=project_root)
    else:
        _chat_sync(session_id, full_message, no_rag, server, json_out, project_id=project, project_root=project_root)


def _chat_sync(session_id: str, message: str, no_rag: bool, server: str | None, json_out: bool, project_id: int | None = None, project_root: str | None = None):
    """Send the message and wait for the reply: the same chat turn the
    streaming path starts (tools, memories, plan mode), answered in one
    response. A tool that needs approval is declined, since nothing here can
    show the card; use the streaming chat for those."""
    try:
        client = get_client(server)
        start_time = time.time()

        body = {
            "session_id": session_id,
            "message": message,
            "wait": True,
            "options": {"use_rag": not no_rag, "agent_screen_active": False},
        }
        if project_id:
            body["project_id"] = project_id
        if project_root:
            body["project_root"] = project_root
            # Build rich context like REPL for external project analysis
            try:
                from llx.utils import populate_project_context, build_cli_context as build_ctx
                from llx.working_memory import empty_working_memory
                mem = empty_working_memory()
                populate_project_context(mem, Path(project_root))
                body["options"]["context"] = build_ctx("", mem)
                body["options"]["cli_working_memory"] = mem
            except Exception:
                pass

        with working("Thinking…", console=console, enabled=not json_out):
            data = client.post("/api/chat/unified", json=body, timeout=long_request_timeout("chat"))

        elapsed = time.time() - start_time

        # Extract response text from API response
        result = data.get("data", data)
        if isinstance(result, str):
            response_text = result
        else:
            response_text = (
                result.get("response", "")
                or result.get("message", "")
                or result.get("content", "")
                or str(result)
            )

        if json_out or output.is_pipe():
            output.print_json(
                {
                    "status": "success",
                    "data": {
                        "session_id": session_id,
                        "response": response_text,
                        "elapsed": round(elapsed, 2),
                    },
                }
            )
        else:
            console.print()
            console.print(Markdown(response_text))
            console.print(f"\n[llx.dim]Session: {session_id[:8]}  |  {elapsed:.1f}s[/llx.dim]")

        save_session(session_id, message[:80])

    except LlxError as e:
        raise output.fail(e)


def _chat_export(session_id: str, server: str | None, output_file: Path | None, json_out: bool):
    """Export conversation history to markdown."""
    try:
        client = get_client(server)
        data = client.get(f"/api/enhanced-chat/{session_id}/history", limit=500)
        messages = data.get("messages", [])
        if isinstance(messages, dict):
            messages = []

        # With -o the file is the output, piped or not; JSON is for --json or a bare pipe.
        if json_out or (output.is_pipe() and not output_file):
            output.print_json(
                {"status": "success", "data": {"session_id": session_id, "messages": messages}}
            )
            return

        lines = [f"# Chat Export — Session {session_id[:8]}...", ""]
        for msg in messages:
            role = msg.get("role", "unknown")
            content = msg.get("content", "")
            ts = msg.get("timestamp", "")
            prefix = "## User" if role == "user" else "## Assistant"
            if ts:
                lines.append(f"{prefix} ({ts})")
            else:
                lines.append(prefix)
            lines.append("")
            lines.append((content or "").strip())
            lines.append("")

        markdown = "\n".join(lines)
        if output_file:
            output_file.write_text(markdown, encoding="utf-8")
            output.print_success(f"Exported {len(messages)} messages to {output_file}")
        else:
            print(markdown)

    except LlxError as e:
        raise output.fail(e)


def _chat_streaming(session_id: str, message: str, no_rag: bool, server: str | None, json_out: bool, project_id: int | None = None, project_root: str | None = None):
    """Send chat via /api/chat/unified with Socket.IO streaming."""
    import signal

    from llx.global_opts import get_global_verbose
    from llx.streaming import ChatRenderer, LlxStreamer, TurnCollector

    try:
        client = get_client(server)
        streamer = LlxStreamer(server_url=client.server_url)
        start_time = time.time()

        # A terminal gets the live status line and the rendered reply; --json
        # and pipes get only the final text (status lines on stderr with --verbose).
        interactive = not json_out and not output.is_pipe()
        if interactive:
            turn = ChatRenderer(server_url=client.server_url, console=console)
        else:
            turn = TurnCollector(echo_status=get_global_verbose())
        turn.start()

        original_sigint = signal.getsignal(signal.SIGINT)

        def sigint_handler(sig, frame):
            streamer.hard_abort(session_id, client)
            console.print("\n[llx.warning]Aborted.[/llx.warning]")
            streamer.disconnect()
            signal.signal(signal.SIGINT, original_sigint)
            raise typer.Exit(0)

        try:
            # Connect streaming first. Approval requests are pulled from the
            # streamer in wait_for_completion — never from the socketio receive
            # thread, which would deadlock the event stream.
            streamer.stream_chat(session_id=session_id, **turn.stream_callbacks())

            signal.signal(signal.SIGINT, sigint_handler)

            # Post the message to unified chat (streaming endpoint).
            # One-shot `guaardvark chat` has no persistent /agent toggle context,
            # so agent_screen_active defaults to False — backend routes through
            # the normal ReACT path with web/tool access, not screen actions.
            body = {
                "session_id": session_id,
                "message": message,
                "options": {"use_rag": not no_rag, "agent_screen_active": False},
            }
            if project_id:
                body["project_id"] = project_id
            if project_root:
                body["project_root"] = project_root
                try:
                    from llx.utils import populate_project_context, build_cli_context as build_ctx
                    from llx.working_memory import empty_working_memory
                    mem = empty_working_memory()
                    populate_project_context(mem, Path(project_root))
                    body["options"]["context"] = build_ctx("", mem)
                    body["options"]["cli_working_memory"] = mem
                except Exception:
                    pass

            for attempt in range(2):
                try:
                    client.post("/api/chat/unified", json=body)
                    break
                except LlxError as e:
                    if e.status_code == 409 and attempt == 0:
                        try:
                            client.abort_session(session_id)
                        except Exception:
                            pass
                        continue
                    raise

            stream_failed = False
            if not interactive:
                completed = streamer.wait_for_completion(approval_handler=None)
                if not completed:
                    streamer.hard_abort(session_id, client)
                full_response = turn.text
                if turn.error:
                    full_response += f"\n[ERROR] {turn.error}"
                # A script reading the exit code or "status" must see the failure.
                stream_failed = bool(turn.error) or not completed
                if json_out:
                    output.print_json(
                        {
                            "status": "error" if turn.error else ("success" if completed else "timeout"),
                            "data": {
                                "session_id": session_id,
                                "response": full_response,
                                "elapsed": round(time.time() - start_time, 2),
                            },
                        }
                    )
                else:
                    print(full_response)
            else:
                completed = False
                try:
                    completed = streamer.wait_for_completion(
                        approval_handler=turn.prompt_for_approval,
                        esc_stops=True,
                    )
                except KeyboardInterrupt:
                    streamer.hard_abort(session_id, client)
                    console.print("[llx.dim]Chat aborted.[/llx.dim]")
                    completed = True
                finally:
                    turn.stop()

                if not completed:
                    stream_failed = True
                    streamer.hard_abort(session_id, client)
                    console.print(
                        "\n[llx.error]No response after 5 minutes of silence — session aborted.[/llx.error]"
                    )

                elapsed = time.time() - start_time
                console.print(f"[llx.dim]Session: {session_id[:8]}  |  {elapsed:.1f}s[/llx.dim]")
        finally:
            turn.stop()
            signal.signal(signal.SIGINT, original_sigint)

        save_session(session_id, message[:80])
        streamer.disconnect()
        if stream_failed:
            raise typer.Exit(1)

    except LlxError as e:
        raise output.fail(e)
