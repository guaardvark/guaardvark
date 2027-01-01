#!/usr/bin/env python3
"""
System Tools
Safe, read-only system operations for agents.
"""

import fnmatch
import logging
import os
import re
import subprocess
import shlex
import time
from typing import List, Dict, Any, Optional

from backend.services.agent_tools import BaseTool, ToolParameter, ToolResult

logger = logging.getLogger(__name__)

# Error-output redirects a model adds out of habit; see SystemCommandTool.execute.
_STDERR_REDIRECT_RE = re.compile(r"\s+2>\s*/dev/null\b|\s+2>&1")


class SystemCommandTool(BaseTool):
    """
    Executes safe, read-only system commands.
    """
    
    name = "system_command"
    reads_outside = "command output"
    read_only = True
    plan_research = False
    description = (
        "Inspect local project files and directories (ls, grep, cat, find). Only for filesystem "
        "operations, NOT for looking up general information — use web_search for that. Runs one "
        "command without a shell: pipes (|), ;, &&, ||, backticks, $( ) and redirects are refused, "
        "so make one call per command. Allowed: ls, grep, cat, find, wc, head, tail, pwd, whoami, "
        "date, echo. Relative paths start at the Guaardvark folder. To find a file by name, "
        "find_files is faster and skips build folders."
    )
    chat_summary = (
        "Run ONE read-only command on local files: ls, grep, cat, find, wc, head, tail. No pipes, "
        ";, &&, ||, $( ) or redirects; one command per call. To find files by name use find_files."
    )
    is_dangerous = False # Explicitly safe because of whitelist
    requires_approval = True
    # ls and find listings are the answer; 500 characters held a dozen paths.
    observation_chars = 2000
    
    # Whitelist of allowed commands
    ALLOWED_COMMANDS = [
        "ls", "grep", "cat", "find", "wc", "head", "tail", "pwd", "whoami", "date", "echo"
    ]
    
    parameters = {
        "command": ToolParameter(
            name="command",
            type="string",
            required=True,
            description="The command to execute (e.g., 'ls -la', 'grep pattern file.txt')"
        ),
        "cwd": ToolParameter(
            name="cwd",
            type="string",
            required=False,
            description="Working directory. Default: the chat's project folder when it has one, else Guaardvark's folder",
            default=None
        )
    }
    
    # find(1) expressions that execute programs, delete or write files.
    # -files0-from reads start paths from a file and prints its lines in errors.
    FIND_FORBIDDEN = {"-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0",
                      "-fprintf", "-fls", "-files0-from"}
    # Options whose next argument is a value, not a path.
    VALUE_OPTIONS = {
        "grep": {"-m", "--max-count", "-A", "-B", "-C", "--after-context", "--before-context",
                 "--context", "--label", "-d", "-D"},
        "head": {"-n", "-c", "--lines", "--bytes"},
        "tail": {"-n", "-c", "--lines", "--bytes"},
        "ls": {"-I", "--ignore", "--hide", "-w", "--width", "-T", "--tabsize", "--sort", "--time-style"},
    }
    NO_PATH_COMMANDS = {"pwd", "whoami", "date", "echo"}

    @staticmethod
    def _allowed_roots(turn_root=None):
        """Where "Project folder only" lets tools go: Guaardvark's folder,
        GUAARDVARK_ALLOWED_PATHS, and the chat's project folder when it has one."""
        from backend import config

        roots = [str(config.GUAARDVARK_ROOT)] + list(getattr(config, "ALLOWED_AUTOMATION_PATHS", []))
        return roots + [turn_root] if turn_root else roots

    def _path_args(self, base_cmd, args):
        """The args that name files or directories (checked for credential files
        and, when paths are confined, for containment)."""
        return self._scan_args(base_cmd, args)[0]

    def _scan_args(self, base_cmd, args):
        """``(paths, options_end)``: the args that name files or directories,
        and the index of the "--" that ends the options (``len(args)`` without one)."""
        paths, skip_next, pattern_seen = [], False, False
        value_opts = self.VALUE_OPTIONS.get(base_cmd, set())
        find_expr = False
        options_end = len(args)
        for i, arg in enumerate(args):
            if skip_next:
                skip_next = False
                continue
            if i > options_end:
                # After "--" every argument is an operand, dash or not.
                if base_cmd == "grep" and not pattern_seen:
                    pattern_seen = True
                    continue
                paths.append(arg)
                continue
            if base_cmd == "find":
                if not find_expr:
                    # Options that come before the start paths.
                    if arg in ("-L", "-H", "-P", "--") or arg.startswith("-O"):
                        continue
                    if arg == "-D":
                        skip_next = True
                        continue
                if find_expr or arg.startswith("-") or arg in ("(", ")", "!", ","):
                    find_expr = True  # everything after the first expression token is expression
                    continue
                paths.append(arg)
                continue
            if arg == "--":
                options_end = i
                continue
            if base_cmd == "grep" and arg.startswith("--"):
                # --regexp=PAT and --file=FILE carry their value; getopt also
                # accepts a unique prefix of --regexp.
                name, eq, value = arg.partition("=")
                if len(name) >= 5 and "--regexp".startswith(name):
                    pattern_seen, skip_next = True, not eq
                    continue
                if name == "--file":
                    pattern_seen = True
                    if eq:
                        paths.append(value)
                    elif i + 1 < len(args):
                        paths.append(args[i + 1])
                    skip_next = not eq
                    continue
            elif base_cmd == "grep" and arg.startswith("-") and len(arg) > 1:
                # A short cluster: -e and -f end it, with their value attached
                # ("-e." / "-fpatterns.txt") or in the next argument.
                handled = False
                for pos, ch in enumerate(arg[1:], start=1):
                    rest = arg[pos + 1:]
                    if ch == "e":
                        pattern_seen, skip_next, handled = True, not rest, True
                    elif ch == "f":
                        pattern_seen, handled = True, True
                        if rest:
                            paths.append(rest)
                        elif i + 1 < len(args):
                            paths.append(args[i + 1])
                        skip_next = not rest
                    elif ch in "ABCmdD":
                        skip_next, handled = not rest, True
                    if handled:
                        break
                continue
            if arg in value_opts:
                skip_next = True
                continue
            if arg.startswith("-"):
                continue
            if base_cmd == "grep" and not pattern_seen:
                pattern_seen = True  # first positional is the pattern
                continue
            paths.append(arg)
        return paths, options_end

    def outcome_checks(self, params, result) -> list:
        meta = result.metadata if isinstance(result.metadata, dict) else {}
        return [{"kind": "exit_code", "code": meta["returncode"]}] if "returncode" in meta else []

    def execute(self, **kwargs) -> ToolResult:
        """Execute the system command"""
        from backend.utils.path_safety import is_sensitive

        command_str = kwargs.get("command", "")
        cwd = kwargs.get("cwd")
        
        if not command_str:
            return ToolResult(success=False, error="Command is required")

        # There is no shell, so "2>/dev/null" would reach find or grep as a
        # path and fail the call. Error output already comes back with the
        # result, which is all these redirects are ever asked to do.
        command_str = _STDERR_REDIRECT_RE.sub("", command_str).strip()
            
        # Security check: Parse command and check against whitelist
        try:
            parts = shlex.split(command_str)
            if not parts:
                return ToolResult(success=False, error="Empty command")
            # No shell expands "~", and find_files reports paths that way, so a
            # path copied from its result named a folder literally called "~".
            parts = [os.path.expanduser(p) if p.startswith("~") else p for p in parts]
            if cwd and str(cwd).startswith("~"):
                cwd = os.path.expanduser(str(cwd))
                
            base_cmd = parts[0]
            if base_cmd not in self.ALLOWED_COMMANDS:
                return ToolResult(
                    success=False, 
                    error=f"Command '{base_cmd}' is not allowed. Allowed: {', '.join(self.ALLOWED_COMMANDS)}"
                )
                
            # Prevent chaining or piping which might bypass checks (simple check)
            if any(c in command_str for c in [";", "|", "&", "`", "$("]):
                 return ToolResult(
                    success=False, 
                    error=(
                        "Only one command per call: pipes (|), ;, &&, ||, backticks and $( ) are "
                        "refused. Make a separate system_command call for each command, e.g. "
                        "find ~/Documents -iname '*report*'. To find files by name, find_files is simpler."
                    ),
                )
            # Only a standalone operator is a redirect; "<div" or ">=" can be a grep pattern.
            if any(p in (">", ">>", "<", "1>", "2>", "&>") for p in parts[1:]):
                return ToolResult(
                    success=False,
                    error="Redirects are not supported: there is no shell, and the output comes back to you directly. Drop the redirect and run the command again.",
                )

            # Options that read a list of names or dates from a file print that
            # file's lines back in their error messages.
            if base_cmd == "date" and any(
                (a.startswith("--") and len(a.partition("=")[0]) >= 3 and "--file".startswith(a.partition("=")[0]))
                or (a.startswith("-") and not a.startswith("--") and "f" in a)
                for a in parts[1:]
            ):
                return ToolResult(success=False, error="date -f/--file is not allowed: it reads a file")
            if base_cmd == "wc" and any(a.startswith("--f") for a in parts[1:]):
                return ToolResult(success=False, error="wc --files0-from is not allowed: name the files directly")

            if base_cmd == "find":
                bad = [a for a in parts[1:] if a in self.FIND_FORBIDDEN or a.startswith("-fprint")]
                if bad:
                    return ToolResult(
                        success=False,
                        error=f"find actions that run programs or modify files are not allowed: {', '.join(bad)}",
                    )
        except Exception as e:
            return ToolResult(success=False, error=f"Failed to parse command: {e}")

        from backend.services.project_root import turn_project_root

        turn_root = turn_project_root(self)
        if not cwd and turn_root:
            cwd = turn_root

        from backend.utils.settings_utils import get_confine_tool_paths

        if get_confine_tool_paths():
            # Settings → Agents → "Project folder only": the working directory
            # and every path argument stay inside the project and
            # GUAARDVARK_ALLOWED_PATHS.
            from backend import config
            from backend.utils.path_safety import is_within

            roots = self._allowed_roots(turn_root)
            cwd = cwd or str(config.GUAARDVARK_ROOT)
            if not is_within(cwd, roots):
                return ToolResult(success=False, error=f"cwd '{cwd}' is outside the allowed directories")
            if base_cmd not in self.NO_PATH_COMMANDS:
                for path in self._path_args(base_cmd, parts[1:]):
                    if not is_within(path, roots, base=cwd):
                        return ToolResult(
                            success=False,
                            error=(f"'{path}' is outside the project folder and GUAARDVARK_ALLOWED_PATHS "
                                   f"(Settings → Agents → Project folder only is on)"),
                        )

        if base_cmd not in self.NO_PATH_COMMANDS:
            for path in self._path_args(base_cmd, parts[1:]):
                if is_sensitive(path):
                    return ToolResult(success=False, error=f"'{path}' may contain credentials and cannot be read")

        if base_cmd == "grep":
            # Recursive greps must not print secrets from credential files.
            from backend.utils.path_safety import SENSITIVE_PATTERNS

            excludes = [f"--exclude={p}" for p in SENSITIVE_PATTERNS]
            args = parts[1:]
            end = self._scan_args("grep", args)[1]
            # grep lets the last matching --include/--exclude win, so a caller's
            # --include would re-admit a credential file: repeat ours after the
            # caller's options. The first is doubled in case a trailing option
            # that wants a value takes it.
            again = excludes[:1] + excludes if any(a.startswith("--inc") for a in args[:end]) else []
            parts = parts[:1] + excludes + ["--exclude-dir=.git"] + args[:end] + again + args[end:]

        try:
            # Execute
            result = subprocess.run(
                parts, 
                capture_output=True, 
                text=True, 
                cwd=cwd,
                timeout=10
            )
            
            return ToolResult(
                success=result.returncode == 0,
                output=result.stdout + result.stderr,
                metadata={
                    "returncode": result.returncode,
                    "command": command_str
                }
            )
            
        except subprocess.TimeoutExpired:
            return ToolResult(success=False, error="Command timed out")
        except Exception as e:
            logger.error(f"System command execution failed: {e}", exc_info=True)
            return ToolResult(success=False, error=str(e))


# Folders that are never what a person means by "my files", and that turn a
# name search into a crawl: dependency trees, caches and version control.
_FIND_SKIP_DIRS = {
    "node_modules", "venv", ".venv", "env", "__pycache__", "site-packages", ".git", ".hg",
    ".svn", ".cache", ".npm", ".cargo", ".rustup", "snap", ".local", ".mozilla", ".config",
}
_FIND_TIME_BUDGET_S = 8.0
_SEPARATORS = re.compile(r"[\s_\-.]+")


def _loose(text: str) -> str:
    """Lowercase with runs of spaces, underscores, dashes and dots made one space."""
    return _SEPARATORS.sub(" ", text.lower()).strip()


def _home_relative(path: str) -> str:
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path == home or path.startswith(home + os.sep) else path


class FindFilesTool(BaseTool):
    """Find files and folders by name, without a shell."""

    name = "find_files"
    read_only = True
    idempotent = True
    # Searching outside Guaardvark's own folders reads the names of the
    # person's files, so it asks first, as system_command does. Inside them
    # it does not: see needs_approval.
    requires_approval = True
    observation_chars = 3000
    chat_summary = (
        "Find files or folders on this computer whose name contains some text. Searches the person's "
        "library folders and Guaardvark's uploads and outputs unless path is given; path='~' searches "
        "the home folder (asks the user first)."
    )
    description = (
        "Find files and folders whose name contains some text, case-insensitive, with spaces, "
        "underscores, dashes and dots treated alike (so 'drug commercial' finds "
        "Drug_Commercial_v2.mp4); * and ? work as wildcards. Searches the person's library folders "
        "(Settings > Knowledge) and Guaardvark's uploads and outputs folders unless path names "
        "another folder ('~' is the home folder, a relative path starts there). Searching outside "
        "those folders asks the user first. Skips hidden "
        "folders, dependency and cache folders, and other drives mounted inside the path; stops "
        "after 8 seconds. Reports each match with its size and date. For Guaardvark's own projects, "
        "clients and documents use find_records."
    )
    parameters = {
        "name": ToolParameter(
            name="name", type="string", required=True,
            description="Text the file or folder name contains, e.g. 'drug commercial' or '*.mp4'.",
        ),
        "path": ToolParameter(
            name="path", type="string", required=False,
            description="Folder to search: '~' for home, or a path. Default: Guaardvark's uploads and outputs.",
        ),
        "kind": ToolParameter(
            name="kind", type="string", required=False, default="any", enum=["any", "files", "folders"],
            description="any (default), files or folders.",
        ),
        "limit": ToolParameter(
            name="limit", type="int", required=False, default=50, minimum=1, maximum=200,
            description="Most matches to report, 1-200 (default 50).",
        ),
    }

    @staticmethod
    def _own_roots() -> List[str]:
        from backend import config
        return [str(config.UPLOAD_DIR), str(config.OUTPUT_DIR)]

    def _roots(self, path: Optional[str]) -> List[str]:
        if not path or not str(path).strip():
            from backend.services.project_root import turn_project_root
            turn_root = turn_project_root(self)
            return ([turn_root] if turn_root else []) + self._own_roots()
        raw = os.path.expanduser(str(path).strip())
        if not os.path.isabs(raw):
            raw = os.path.join(os.path.expanduser("~"), raw)
        return [os.path.realpath(raw)]

    def needs_approval(self, params: Dict[str, Any]) -> bool:
        """Ask only when the search reaches past Guaardvark's own folders."""
        from backend.utils.path_safety import is_within

        from backend.services.project_root import turn_project_root

        own = self._own_roots() + _library_roots()
        turn_root = turn_project_root(self)
        if turn_root:
            own = own + [turn_root]
        return not all(is_within(root, own) for root in self._roots(params.get("path")))

    def execute(self, name: str = None, path: str = None, kind: str = None, limit: int = None,
                **_ignored) -> ToolResult:
        from backend.utils.path_safety import is_sensitive, is_within
        from backend.utils.settings_utils import get_confine_tool_paths

        needle = (name or "").strip()
        if not needle:
            return ToolResult(success=False, error="name is required: the text the file or folder name contains.")
        kind = (kind or "any").strip().lower()
        if kind not in ("any", "files", "folders"):
            kind = "any"
        try:
            limit = max(1, min(int(limit or 50), 200))
        except (TypeError, ValueError):
            limit = 50

        roots = self._roots(path)
        missing = [r for r in roots if not os.path.isdir(r)]
        if path and missing:
            return ToolResult(success=False, error=f"No folder at {_home_relative(missing[0])}.")
        roots = [r for r in roots if os.path.isdir(r)]
        if get_confine_tool_paths():
            from backend.services.project_root import turn_project_root
            allowed = SystemCommandTool._allowed_roots(turn_project_root(self))
            outside = [r for r in roots if not is_within(r, allowed)]
            if outside:
                return ToolResult(success=False, error=(
                    f"{_home_relative(outside[0])} is outside the project folder and "
                    "GUAARDVARK_ALLOWED_PATHS (Settings → File access → Project folder only is on)."
                ))

        # Library folders are answered from their catalog: no walk, no time limit.
        catalog = _catalog_find(needle, kind, limit, path, roots)
        if catalog is not None and path:
            return _render_catalog_hits(needle, catalog, limit)
        catalog_hits = []
        if catalog is not None:
            roots = [r for r in roots if not is_within(r, catalog["folders"])]
            catalog_hits = [(m[0], m[1]) for m in catalog["matches"] if not is_sensitive(m[0])]

        wildcard = any(c in needle for c in "*?")
        pattern = needle.lower()
        loose = _loose(needle)

        def matches(entry: str) -> bool:
            if wildcard:
                return fnmatch.fnmatchcase(entry.lower(), pattern)
            return loose in _loose(entry)

        started = time.monotonic()
        found, folders_seen, timed_out = list(catalog_hits), 0, False
        for root in roots:
            if len(found) >= limit:
                break
            root_dev = os.stat(root).st_dev
            for current, dirs, files in os.walk(root):
                folders_seen += 1
                if time.monotonic() - started > _FIND_TIME_BUDGET_S:
                    timed_out = True
                    break
                kept = []
                for d in dirs:
                    full = os.path.join(current, d)
                    if d.startswith(".") or d in _FIND_SKIP_DIRS:
                        continue
                    try:
                        if os.stat(full).st_dev != root_dev:
                            continue  # another drive mounted inside the path
                    except OSError:
                        continue
                    kept.append(d)
                    if kind != "files" and matches(d):
                        found.append((full, True))
                dirs[:] = kept
                if kind != "folders":
                    for f in files:
                        if not f.startswith(".") and not is_sensitive(f) and matches(f):
                            found.append((os.path.join(current, f), False))
                if len(found) >= limit:
                    break
            if timed_out or len(found) >= limit:
                break

        elapsed = time.monotonic() - started
        where = ", ".join(_home_relative(r) for r in roots) or "(no folder to search)"
        if catalog is not None and catalog["folders"]:
            where = ", ".join(_home_relative(r) for r in catalog["folders"] + roots)
        if not found:
            note = " Stopped after 8 seconds; name a smaller folder with path." if timed_out else ""
            return ToolResult(success=True, output=(
                f"No file or folder named like '{needle}' under {where} "
                f"({elapsed:.1f}s).{note} search_files looks for words inside files."
            ), metadata={"count": 0})

        total = len(found) + (max(0, catalog["total"] - len(catalog_hits)) if catalog is not None else 0)
        lines = [f"FILES named like '{needle}' under {where} — {total} found"
                 + (f", first {limit} shown" if total > limit else "")
                 + (" (stopped after 8 seconds; more may exist)" if timed_out else "")]
        for full, is_dir in found[:limit]:
            try:
                st = os.stat(full)
                stamp = time.strftime("%Y-%m-%d", time.localtime(st.st_mtime))
                size = "folder" if is_dir else _human_size(st.st_size)
            except OSError:
                stamp, size = "", "folder" if is_dir else "?"
            lines.append(f"  - {_home_relative(full)} · {size}" + (f" · {stamp}" if stamp else ""))
        return ToolResult(success=True, output="\n".join(lines), metadata={"count": len(found[:limit])})


def _library_roots() -> List[str]:
    """The person's library folders: read without asking, because adding one is the consent."""
    try:
        from backend.services import library_service
        return library_service.folder_roots()
    except Exception:
        return []


def _catalog_find(needle: str, kind: str, limit: int, path: Optional[str], roots: List[str]) -> Optional[Dict[str, Any]]:
    """Name matches from the library catalog, or None when it does not apply:
    no library folders, or `path` points outside all of them."""
    from backend.utils.path_safety import is_within
    try:
        from backend.services import library_service
        folders = library_service.folder_roots()
        if not folders:
            return None
        if path and not all(is_within(r, folders) for r in roots):
            return None
        library_service.refresh_stale()
        return library_service.find(needle, kind, limit, under=roots[0] if path else None)
    except Exception as e:
        logger.debug("Library catalog lookup unavailable (%s)", e)
        return None


def _render_catalog_hits(needle: str, catalog: Dict[str, Any], limit: int) -> ToolResult:
    from backend.utils.path_safety import is_sensitive
    where = ", ".join(_home_relative(r) for r in catalog["folders"]) or "the library"
    matches = [m for m in catalog["matches"] if not is_sensitive(m[0])]
    if not matches:
        return ToolResult(success=True, output=(
            f"No file or folder named like '{needle}' under {where}. "
            "search_files looks for words inside files."
        ), metadata={"count": 0})
    total = catalog["total"]
    lines = [f"FILES named like '{needle}' under {where} — {total} found"
             + (f", first {len(matches)} shown (folders first, shortest paths first)" if total > len(matches) else "")]
    for full, is_dir, size, mtime in matches[:limit]:
        stamp = time.strftime("%Y-%m-%d", time.localtime(mtime)) if mtime else ""
        lines.append(f"  - {_home_relative(full)} · {'folder' if is_dir else _human_size(size)}"
                     + (f" · {stamp}" if stamp else ""))
    return ToolResult(success=True, output="\n".join(lines), metadata={"count": len(matches[:limit]), "total": total})


class SearchFilesTool(BaseTool):
    """Find files in the library folders by the words inside them."""

    name = "search_files"
    read_only = True
    idempotent = True
    observation_chars = 3000
    chat_summary = (
        "Find files in the person's library folders that contain some exact words, with the matching "
        "lines. For 'which file mentions X' and for names find_files and the knowledge base did not find."
    )
    description = (
        "Search inside the text files of the person's library folders (Settings > Knowledge) for exact "
        "words, any case, and return the files that contain them with their first matching lines. "
        "Reads the files where they are; nothing needs to be indexed. Looks first in folders whose "
        "name shares a word with the query, then through every text file, newest first, for up to "
        "15 seconds; the first line of the reply says how much was covered. Use short exact wording "
        "(a name, a phrase), not a question. path narrows to one folder. Text formats only (notes, "
        "Markdown, code, JSON, HTML, CSV); for PDFs and Office files use search_knowledge_base. "
        "read_file opens a file it finds."
    )
    parameters = {
        "query": ToolParameter(
            name="query", type="string", required=True,
            description="Exact words to look for, e.g. 'Music Monetization Project' or 'invoice 1042'.",
        ),
        "path": ToolParameter(
            name="path", type="string", required=False,
            description="A folder inside a library folder to search, e.g. '~/Documents/clients'. Default: all library folders.",
        ),
        "file_name": ToolParameter(
            name="file_name", type="string", required=False,
            description="Only files whose name matches, with * and ? wildcards, e.g. '*.md' or 'README*'.",
        ),
        "limit": ToolParameter(
            name="limit", type="int", required=False, default=10, minimum=1, maximum=50,
            description="Most files to report, 1-50 (default 10).",
        ),
    }

    def execute(self, query: str = None, path: str = None, file_name: str = None, limit: int = None,
                **_ignored) -> ToolResult:
        from backend.services import library_service
        from backend.utils.path_safety import is_within

        words = (query or "").strip()
        if len(words) < 3:
            return ToolResult(success=False, error="query is required: the exact words to look for (3 characters or more).")
        try:
            limit = max(1, min(int(limit or 10), 50))
        except (TypeError, ValueError):
            limit = 10
        folders = library_service.folder_roots()
        if not folders:
            return ToolResult(success=True, output=(
                "There are no library folders yet, so there is nothing to search. The person adds the "
                "folders Guaardvark may read in Settings > Knowledge > Library folders."
            ), metadata={"count": 0})
        under = None
        if path and str(path).strip():
            under = os.path.realpath(os.path.expanduser(str(path).strip()))
            if not is_within(under, folders):
                return ToolResult(success=False, error=(
                    f"{_home_relative(under)} is not inside a library folder. Library folders: "
                    + ", ".join(_home_relative(f) for f in folders) + "."
                ))
        library_service.refresh_stale()
        res = library_service.search_content(words, under=under, name_glob=(file_name or "").strip() or None, limit=limit)
        where = _home_relative(under) if under else ", ".join(_home_relative(f) for f in folders)
        if res["scope"] == "likely":
            cover = (f"looked in the {res['searched']:,} text files of folders named like the query; "
                     "other folders were not read")
        elif res["complete"]:
            cover = f"every one of the {res['searched']:,} text files read"
        else:
            cover = (f"read {res['searched']:,} of {res['candidates']:,} text files, newest first, in "
                     f"{res['seconds']:.0f}s; the rest were not read, so pass path to look in one folder")
        if not res["hits"]:
            return ToolResult(success=True, output=(
                f"No text file under {where} contains '{words}' ({cover}). "
                "Try fewer or different words, or find_files for a file or folder name."
            ), metadata={"count": 0, "complete": res["complete"]})
        lines = [f"FILES containing '{words}' under {where} — {len(res['hits'])} found ({cover})"]
        for hit in res["hits"]:
            lines.append(f"  - {_home_relative(hit['path'])}")
            for line in hit["lines"][:2]:
                lines.append(f"      {line[:200]}")
        return ToolResult(success=True, output="\n".join(lines),
                          metadata={"count": len(res["hits"]), "complete": res["complete"]})


# The most text read_file returns in one call.
_READ_FILE_CHARS = 8000


def _document_lines(path: str, head: bytes):
    """The text of a PDF or Word file as lines, read page by page as they are
    asked for; None for any other file. A PDF's pages are marked "[page N]". A
    scanned PDF has no text layer and yields only the page marks."""
    if head.startswith(b"%PDF-"):
        def pdf_lines():
            from pypdf import PdfReader
            reader = PdfReader(path)
            for number, page in enumerate(reader.pages, 1):
                yield f"[page {number} of {len(reader.pages)}]"
                yield from (page.extract_text() or "").splitlines()
        return pdf_lines()
    if path.lower().endswith(".docx") and head.startswith(b"PK"):
        try:
            import docx
        except ImportError:
            return None

        def docx_lines():
            document = docx.Document(path)
            for paragraph in document.paragraphs:
                if paragraph.text.strip():
                    yield paragraph.text
            for table in document.tables:
                for row in table.rows:
                    yield " | ".join(cell.text.strip() for cell in row.cells)
        return docx_lines()
    return None


class ReadFileTool(BaseTool):
    """Read a text file from a library folder or Guaardvark's own folders."""

    name = "read_file"
    read_only = True
    idempotent = True
    # Reading outside the library and Guaardvark's folders asks first: see needs_approval.
    requires_approval = True
    observation_chars = _READ_FILE_CHARS + 400
    chat_summary = (
        "Read a file where it is (notes, Markdown, code, JSON, HTML, CSV, PDF, Word), from a path that "
        "find_files or search_files returned. Files in the library folders are read without asking."
    )
    description = (
        "Read a text, PDF or Word file from disk, by the path find_files or search_files printed ('~' is the home "
        "folder). Returns up to 8,000 characters starting at start_line, with line numbers, and says "
        "when more remains. Files in the person's library folders and Guaardvark's uploads and outputs "
        "are read without asking; anything else asks the user first. Not for spreadsheets, slides or "
        "pictures (process_file reads those), nor for Guaardvark's own source (read_code)."
    )
    parameters = {
        "path": ToolParameter(
            name="path", type="string", required=True,
            description="The file to read, e.g. '~/Documents/plan/README.md'.",
        ),
        "start_line": ToolParameter(
            name="start_line", type="int", required=False, default=1, minimum=1,
            description="First line to return (default 1), to continue a long file.",
        ),
    }

    @staticmethod
    def _resolve(path: Optional[str]) -> str:
        raw = os.path.expanduser(str(path or "").strip())
        if raw and not os.path.isabs(raw):
            raw = os.path.join(os.path.expanduser("~"), raw)
        return os.path.realpath(raw) if raw else ""

    def needs_approval(self, params: Dict[str, Any]) -> bool:
        from backend.utils.path_safety import is_within
        from backend.services.project_root import turn_project_root

        own = FindFilesTool._own_roots() + _library_roots()
        turn_root = turn_project_root(self)
        if turn_root:
            own.append(turn_root)
        target = self._resolve(params.get("path"))
        return not (target and is_within(target, own))

    def execute(self, path: str = None, start_line: int = None, **_ignored) -> ToolResult:
        from backend.services.document_path_resolver import document_at
        from backend.utils.path_safety import is_sensitive

        target = self._resolve(path)
        if not target:
            return ToolResult(success=False, error="path is required: the file to read.")
        shown = _home_relative(target)
        if is_sensitive(target):
            return ToolResult(success=False, error=f"{shown} holds credentials and is not read.")
        if os.path.isdir(target):
            try:
                names = sorted(n for n in os.listdir(target) if not n.startswith("."))
            except OSError as e:
                return ToolResult(success=False, error=f"Could not list {shown}: {e.strerror or e}.")
            listing = "\n".join(
                f"  - {n}{'/' if os.path.isdir(os.path.join(target, n)) else ''}" for n in names[:200])
            more = f"\n  ... and {len(names) - 200} more" if len(names) > 200 else ""
            return ToolResult(success=True, output=f"{shown} is a folder with {len(names)} entries:\n{listing}{more}",
                              metadata={"kind": "folder", "count": len(names)})
        if not os.path.isfile(target):
            return ToolResult(success=False, error=f"No file at {shown}. find_files looks a name up.")
        try:
            with open(target, "rb") as fh:
                head = fh.read(4096)
            lines = _document_lines(target, head)
            if lines is None and b"\x00" in head:
                return ToolResult(success=False, error=(
                    f"{shown} is not a text file. process_file reads Office files and pictures."))
            start = max(1, int(start_line or 1))
            out, used, last, more = [], 0, start - 1, False
            fh = None
            if lines is None:
                lines = fh = open(target, "r", encoding="utf-8", errors="replace")
            try:
                for n, line in enumerate(lines, 1):
                    if n < start:
                        continue
                    line = line.rstrip("\n")
                    if used + len(line) > _READ_FILE_CHARS and out:
                        more = True
                        break
                    out.append(f"{n}: {line[:_READ_FILE_CHARS]}")
                    used += len(line) + 1
                    last = n
            finally:
                if fh is not None:
                    fh.close()
        except Exception as e:  # noqa: BLE001 - a PDF or Word reader raises its own error types
            return ToolResult(success=False, error=f"Could not read {shown}: {e}.")
        if not out:
            return ToolResult(success=True, output=f"{shown} has no line {start}; it is shorter than that.",
                              metadata={"lines": 0})
        tail = f"\n[more follows: call read_file again with start_line={last + 1}]" if more else "\n[end of file]"
        return ToolResult(success=True, output=f"{shown}, lines {start}-{last}:\n" + "\n".join(out) + tail,
                          metadata={"lines": len(out), "more": more, "passages_from": document_at(target)})


def _human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"
