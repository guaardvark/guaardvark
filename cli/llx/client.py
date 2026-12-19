import httpx
from pathlib import Path
from typing import Any

from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception

from llx.config import get_server_url, get_api_key, get_timeout, resolve_timeout
from llx.global_opts import get_global_timeout


_READ_ONLY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _safe_to_retry(exc: BaseException) -> bool:
    """Retry only when a second attempt cannot repeat work on the server.

    Connect failures never reached it. A read timeout on a POST may still be
    running there (a chat on a slow CPU), and sending it again hits the
    duplicate-request guard instead of returning the answer.
    """
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)):
        return True
    if isinstance(exc, httpx.TimeoutException):
        try:
            return exc.request.method.upper() in _READ_ONLY_METHODS
        except RuntimeError:
            return False
    return False


# Requests that run the whole job before they answer. Measured against nothing
# finer than "minutes, not seconds": a full backup copies the database and
# media, an agent run makes many model calls, a CSV is written by the model.
LONG_REQUEST_SECONDS = {
    "backup": 3600.0,
    "agent_run": 1800.0,
    "generate_csv": 1800.0,
    # Above the backend's own 600 s wait on Audio Foundry, so its answer arrives.
    "generate_audio": 660.0,
    # Above the backend's own 900 s hold on a waited chat turn.
    "chat": 930.0,
}


def long_request_timeout(kind: str) -> float:
    """Timeout for a request that waits on a long job, without slowing quick ones.

    A --timeout or GUAARDVARK_TIMEOUT a person gave wins, shorter or not. The
    saved and default timeouts are for quick requests, so they only raise this.
    """
    explicit = get_global_timeout()
    if explicit:
        return float(explicit)
    value, source = resolve_timeout()
    if source.startswith("env"):
        return value
    return max(value, LONG_REQUEST_SECONDS[kind])


def _detail_text(detail) -> str | None:
    """FastAPI's error body ({"detail": ...}, which plugins such as Audio
    Foundry pass through) as one line: a string, or validation errors' messages."""
    if isinstance(detail, str):
        return detail or None
    if isinstance(detail, list):
        msgs = [str(d.get("msg")) for d in detail if isinstance(d, dict) and d.get("msg")]
        return "; ".join(msgs) or None
    return None


class LlxError(Exception):
    """A failed request. ``code`` is the server's error code when it sent one
    (``network_access_off``, ``api_key_required``, ...) and ``data`` its body."""

    def __init__(self, message: str, status_code: int = 0, code: str | None = None, data: dict | None = None):
        self.message = message
        self.status_code = status_code
        self.code = code
        self.data = data or {}
        super().__init__(message)


class LlxConnectionError(LlxError):
    pass


class LlxClient:

    def __init__(self, server_url: str | None = None, api_key: str | None = None, timeout: float | None = None):
        self.server_url = server_url or get_server_url()
        api_key = api_key or get_api_key(self.server_url)
        timeout = timeout or get_global_timeout() or get_timeout()
        headers = {}
        if api_key:
            headers["X-API-Key"] = api_key
        self.http = httpx.Client(
            base_url=self.server_url,
            timeout=float(timeout),
            headers=headers,
        )

    def _handle_response(self, resp: httpx.Response) -> dict:
        try:
            data = resp.json()
        except Exception:
            if resp.status_code >= 400:
                raise LlxError(f"Server returned {resp.status_code}", resp.status_code)
            return {"raw": resp.text}

        if resp.status_code >= 400:
            err = data.get("error") if isinstance(data, dict) else None
            code = data.get("code") if isinstance(data, dict) else None
            # Structured errors carry the readable text in error.message.
            if isinstance(err, dict):
                code = code or err.get("code")
                err = err.get("message") or err.get("code")
            msg = err or (data.get("message") if isinstance(data, dict) else None) \
                or (_detail_text(data.get("detail")) if isinstance(data, dict) else None) \
                or f"HTTP {resp.status_code}"
            raise LlxError(str(msg), resp.status_code, code=code if isinstance(code, str) else None,
                           data=data if isinstance(data, dict) else None)

        return data

    def _request(self, method: str, path: str, **kwargs) -> dict:
        try:
            resp = self._request_with_retry(method, path, **kwargs)
            return self._handle_response(resp)
        except httpx.ConnectError:
            raise LlxConnectionError(
                f"Cannot connect to Guaardvark at {self.server_url}. "
                "Is the server running? Try: guaardvark start"
            )
        except httpx.TimeoutException:
            raise LlxError(
                "Request timed out. The server may be busy processing a long operation.",
                408,
            )

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        retry=retry_if_exception(_safe_to_retry),
        reraise=True,
    )
    def _request_with_retry(self, method: str, path: str, **kwargs):
        return self.http.request(method, path, **kwargs)

    def get(self, endpoint: str, **params) -> dict:
        return self._request("GET", endpoint, params=params)

    def post(self, path: str, json: dict | None = None, **kwargs) -> dict:
        return self._request("POST", path, json=json, **kwargs)

    def put(self, path: str, json: dict | None = None) -> dict:
        return self._request("PUT", path, json=json)

    def patch(self, path: str, json: dict | None = None) -> dict:
        return self._request("PATCH", path, json=json)

    def delete(self, path: str) -> dict:
        return self._request("DELETE", path)

    def upload(self, path: str, file_path: Path, timeout: float | None = None, **extra_fields) -> dict:
        with open(file_path, "rb") as f:
            files = {"file": (file_path.name, f)}
            data = {k: str(v) for k, v in extra_fields.items() if v is not None}
            try:
                if timeout is not None:
                    resp = self.http.post(path, files=files, data=data, timeout=timeout)
                else:
                    resp = self.http.post(path, files=files, data=data)
                return self._handle_response(resp)
            except httpx.TimeoutException:
                raise LlxError(f"Upload of {file_path.name} timed out. Try a longer --timeout.", 408)
            except httpx.ConnectError:
                raise LlxConnectionError(
                    f"Cannot connect to Guaardvark at {self.server_url}. "
                    "Is the server running? Try: guaardvark start"
                )

    def upload_with_progress(self, path: str, file_path: Path, console=None, **extra_fields) -> dict:
        """Upload a file with a Rich progress bar."""
        from rich.progress import Progress, SpinnerColumn, BarColumn, TextColumn, TransferSpeedColumn

        file_size = file_path.stat().st_size
        data = {k: str(v) for k, v in extra_fields.items() if v is not None}

        with Progress(
            SpinnerColumn(),
            TextColumn("[llx.brand]{task.description}"),
            BarColumn(),
            TextColumn("[llx.dim]{task.completed}/{task.total} bytes[/llx.dim]"),
            TransferSpeedColumn(),
            console=console,
        ) as progress:
            task = progress.add_task(f"Uploading {file_path.name}", total=file_size)

            class ProgressReader:
                def __init__(self, fp, callback):
                    self.fp = fp
                    self.callback = callback
                def read(self, size=-1):
                    chunk = self.fp.read(size)
                    if chunk:
                        self.callback(len(chunk))
                    return chunk

            with open(file_path, "rb") as f:
                reader = ProgressReader(f, lambda n: progress.update(task, advance=n))
                files = {"file": (file_path.name, reader)}
                try:
                    resp = self.http.post(path, files=files, data=data)
                    return self._handle_response(resp)
                except httpx.TimeoutException:
                    raise LlxError(f"Upload of {file_path.name} timed out. Try a longer --timeout.", 408)
                except httpx.ConnectError:
                    raise LlxConnectionError(
                        f"Cannot connect to Guaardvark at {self.server_url}. "
                        "Is the server running? Try: guaardvark start"
                    )

    def download(self, path: str, dest: Path, console=None) -> Path:
        """Stream a file to dest. Pass a console to show a progress bar.

        The body goes to a .part file first, so an interrupted download never
        leaves a truncated file under the real name.
        """
        part = dest.with_name(dest.name + ".part")
        try:
            with self.http.stream("GET", path) as resp:
                if resp.status_code >= 400:
                    resp.read()
                    try:
                        self._handle_response(resp)
                    except LlxError as e:
                        raise LlxError(f"Download failed: {e.message}", resp.status_code)
                    raise LlxError(f"Download failed: HTTP {resp.status_code}", resp.status_code)
                dest.parent.mkdir(parents=True, exist_ok=True)
                total = int(resp.headers.get("content-length") or 0) or None
                with open(part, "wb") as f:
                    if console is None:
                        for chunk in resp.iter_bytes(1 << 16):
                            f.write(chunk)
                    else:
                        from rich.progress import (
                            Progress, BarColumn, TextColumn, DownloadColumn, TransferSpeedColumn,
                        )

                        with Progress(
                            TextColumn("[llx.brand]{task.description}"),
                            BarColumn(),
                            DownloadColumn(),
                            TransferSpeedColumn(),
                            console=console,
                            transient=True,
                        ) as progress:
                            task = progress.add_task(dest.name, total=total)
                            for chunk in resp.iter_bytes(1 << 16):
                                f.write(chunk)
                                progress.update(task, advance=len(chunk))
            part.replace(dest)
            return dest
        except httpx.ConnectError:
            raise LlxConnectionError(
                f"Cannot connect to Guaardvark at {self.server_url}. "
                "Is the server running? Try: guaardvark start"
            )
        except httpx.TimeoutException:
            raise LlxError("Download timed out.", 408)
        finally:
            part.unlink(missing_ok=True)

    # --- Agent Tool integration (leverages the rich existing backend tool system) ---
    def list_tools(self) -> dict:
        """List all registered agent tools (names, descriptions, parameters)."""
        return self.get("/api/tools")

    def get_tool_schema(self, name: str) -> dict:
        return self.get(f"/api/tools/{name}")

    def execute_tool(self, tool_name: str, parameters: dict | None = None) -> dict:
        """Execute a backend tool directly via the registry (subject to guards)."""
        return self.post("/api/tools/execute", json={
            "tool_name": tool_name,
            "parameters": parameters or {}
        })

    def direct_tool(self, tool_name: str | None = None, params: dict | None = None,
                    slash_command: str | None = None, slash_args: str = "", **extra) -> dict:
        """Low-level direct tool via unified chat path (used for slash commands like imagine)."""
        body = {
            "tool": tool_name,
            "params": params or {},
            "slash_command": slash_command,
            "slash_args": slash_args,
            **extra,
        }
        return self.post("/api/chat/unified/direct-tool", json=body)

    def abort_session(self, session_id: str) -> dict:
        """Hard-abort an in-flight unified chat session and any active agent task."""
        result = self.post(f"/api/chat/unified/{session_id}/abort")
        try:
            self.post("/api/agent-control/kill")
        except LlxError:
            pass
        return result

    # --- Code intelligence (mirrors frontend/src/api/codeIntelligenceService.js) ---
    def analyze_code(self, file_path, language="text", content=None, custom_prompt=None, rules_cutoff=False):
        """Use backend code intelligence for analysis (same as GUI editor)."""
        payload = {
            "filePath": file_path,
            "language": language,
            "content": content or "",
            "customPrompt": custom_prompt,
            "rulesCutoff": rules_cutoff,
        }
        return self.post("/api/code-intelligence/analyze", json=payload)

    def edit_code_intelligent(self, original_code, edit_instructions, language="javascript", file_path="untitled", rules_cutoff=False):
        """Intelligent edit via backend (matches frontend codeIntelligenceService)."""
        payload = {
            "originalCode": original_code,
            "editInstructions": edit_instructions,
            "language": language,
            "filePath": file_path,
            "rulesCutoff": rules_cutoff,
        }
        return self.post("/api/code-intelligence/edit", json=payload)


def get_client(server: str | None = None) -> LlxClient:
    return LlxClient(server_url=server)
