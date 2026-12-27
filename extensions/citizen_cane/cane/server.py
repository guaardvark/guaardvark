"""The pack's sidecar: a small local HTTP service over cane.service and the job table.

    .venv/bin/python -m cane.server

    GET  /health                 status, version, pid, which programs were found, jobs waiting and running
    GET  /styles                 every style, summarized          GET /styles/ID   one style file
    GET  /schema/edit|style      the JSON schemas
    POST /check                  {"edit": {...}, "style": ID?}  -> every problem, nothing rendered
    POST /jobs                   -> 202, the job. The body is one of
                                   {"kind": "render" | "project" | "full", "edit": {...} | "from": ARRANGE JOB ID,
                                    "style": ID?, "export": PRESET?, "alpha_clips": bool?, "melt_render": bool?,
                                    "workers": int?}       "full" is the MP4 and the Shotcut project together
                                   {"kind": "arrange", "source": {...}, "style": ID, "options": {...}?, "local": bool?}
                                 and any of them may add "title" and "notify", a URL on this machine that is
                                 sent {"id", "status", "progress", "result", "error"} as the job moves on
    GET  /jobs                   GET /jobs/ID[?wait_s=N]  held until the status or stage changes, N up to 25
    POST /jobs/ID/cancel         DELETE /jobs/ID          a finished job's folder and those made from it

It listens on 127.0.0.1 only. A request whose Host header is not this machine's loopback name
(or CANE_HOST) is refused, so a page whose DNS name was pointed here cannot read a reply; and a
POST must be application/json, which a web page on another origin cannot send without a
preflight this service never answers. The standard library's server is enough for that and
adds nothing to the license ledger.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import config, service
from .edit import SCHEMA_PATH as EDIT_SCHEMA, EditError, prepare_edit
from .jobs import KINDS, MAX_WAIT_S, Busy, InUse, JobTable, read_json
from .style import SCHEMA_PATH as STYLE_SCHEMA

MAX_BODY = 4 << 20
JOB_KEYS = {"kind", "edit", "from", "style", "export", "alpha_clips", "melt_render", "workers", "source", "options",
            "local", "notify", "title"}
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]")


class Refused(Exception):
    def __init__(self, status: int, message: str, **extra: Any):
        self.status, self.body = status, {"error": message, **extra}


class App:
    def __init__(self, cfg: config.Config):
        self.cfg = cfg
        self.jobs = JobTable(cfg)

    def health(self) -> Tuple[int, Dict[str, Any]]:
        found = {k: bool(shutil.which(getattr(self.cfg, k))) for k in ("ffmpeg", "ffprobe", "melt")}
        ok = found["ffmpeg"] and found["ffprobe"]
        return (200 if ok else 503), {"status": "healthy" if ok else "degraded", "service": "citizen-cane",
                                      "version": config.VERSION, "pid": os.getpid(), "programs": found,
                                      "out_dir": str(self.cfg.out_dir), "kinds": list(KINDS),
                                      "jobs": self.jobs.counts()}

    def _from(self, job_id: Any) -> Tuple[Dict[str, Any], List[str], Optional[str]]:
        """(edit, folders it reads, style) of a finished arrange job whose plan is ok."""
        origin = self.jobs.get(job_id) if isinstance(job_id, str) else None
        if origin is None:
            raise Refused(404, f"there is no job '{job_id}' to take the cut from")
        if origin["kind"] != "arrange":
            raise Refused(409, f"job {job_id} is a {origin['kind']} job; 'from' takes the id of an arrange job")
        if origin["status"] != "done":
            raise Refused(409, f"job {job_id} is {origin['status']}; its cut can be used once it is done")
        plan = origin["result"] or {}
        if not plan.get("ok"):
            raise Refused(422, "the cut has problems that must be fixed before it can be rendered",
                          problems=plan.get("problems") or [])
        edit = plan.get("edit")
        if isinstance(edit, str):   # the plan may name the file it wrote in place of carrying the edit
            edit = read_json(Path(edit))
        if not isinstance(edit, dict):
            raise Refused(409, f"job {job_id} has no edit in its plan")
        return edit, [str(r) for r in plan.get("roots") or []], origin.get("style")

    def _prepared(self, body: Dict[str, Any]):
        """(prepared edit, style, the folders an arrange job said it reads) for a job on an edit."""
        if "edit" in body and "from" in body:
            raise Refused(400, "send 'edit' or 'from', not both")
        roots: List[str] = []
        style_id = body.get("style")
        if "from" in body:
            edit, roots, planned_style = self._from(body["from"])
            style_id = style_id or planned_style
        else:
            edit = body.get("edit")
            if not isinstance(edit, dict):
                raise Refused(400, "the body needs an 'edit' object")
        if body.get("export"):
            edit = {**edit, "export": body["export"]}
        near = [Path(r).resolve() for r in roots]

        def allowed(path: Path) -> bool:
            p = Path(path).resolve()
            return self.cfg.allows(p) or any(p == r or r in p.parents for r in near)

        try:
            edit, style, _ = prepare_edit(edit, base=self.cfg.base, style_id=style_id, allowed=allowed)
        except EditError as e:
            raise Refused(422, "the edit can't be used as it is", problems=[
                {"where": p.where, "message": p.message, "severity": p.severity} for p in e.problems])
        return edit, style, roots

    def submit(self, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        unknown = sorted(set(body) - JOB_KEYS)
        if unknown:
            raise Refused(400, f"unknown key(s) {unknown}; a job takes {sorted(JOB_KEYS)}")
        kind = body.get("kind")
        if kind not in KINDS:
            raise Refused(400, f"'kind' must be one of {list(KINDS)}")
        workers = body.get("workers")
        if workers is not None and (not isinstance(workers, int) or isinstance(workers, bool) or not 1 <= workers <= 64):
            raise Refused(400, "'workers' must be a whole number from 1 to 64")
        title = body.get("title")
        if title is not None and (not isinstance(title, str) or not title.strip() or len(title) > 200):
            raise Refused(400, "'title' must be text of at most 200 characters")
        notify = body.get("notify")
        if notify is not None:
            url = urllib.parse.urlsplit(notify) if isinstance(notify, str) else None
            if url is None or url.scheme != "http" or (url.hostname or "") not in ("127.0.0.1", "localhost", "::1"):
                raise Refused(400, "'notify' must be an http:// address on this machine (127.0.0.1, localhost or [::1])")
        extra = {"notify": notify, "title": title.strip() if title else None}
        if kind == "arrange":
            return 202, self._arrange(body, extra)
        for key in ("source", "options", "local"):
            if key in body:
                raise Refused(400, f"'{key}' belongs to an arrange job, not a {kind} job")
        edit, style, roots = self._prepared(body)
        options = {"alpha_clips": bool(body.get("alpha_clips")), "melt_render": bool(body.get("melt_render")),
                   "workers": workers}
        return 202, self.jobs.submit(kind, edit, style["gx_style"]["id"], options, origin=body.get("from"),
                                     roots=roots, **extra)

    def _arrange(self, body: Dict[str, Any], extra: Dict[str, Any]) -> Dict[str, Any]:
        for key in ("edit", "from", "export", "alpha_clips", "melt_render", "workers"):
            if key in body:
                raise Refused(400, f"an arrange job takes 'source', 'style', 'options' and 'local', not '{key}'")
        source, options, local = body.get("source"), body.get("options", {}), body.get("local", False)
        if not isinstance(source, dict) or not isinstance(source.get("kind"), str):
            raise Refused(400, "an arrange job needs a 'source' object with a 'kind'")
        if not isinstance(options, dict):
            raise Refused(400, "'options' must be an object")
        if not isinstance(local, bool):
            raise Refused(400, "'local' must be true or false")
        style_id = body.get("style")
        try:
            if not isinstance(style_id, str):
                raise service.NotFound(style_id)
            service.get_style(style_id)
        except service.NotFound:
            raise Refused(422, f"there is no style '{style_id}'; an arrange job needs the id of one",
                          styles=[s["id"] for s in service.list_styles()])
        return self.jobs.submit("arrange", None, style_id, options, source=source, local=local, **extra)

    def remove(self, job_id: str) -> Tuple[int, Dict[str, Any]]:
        try:
            removed = self.jobs.remove(job_id)
        except Busy as b:
            raise Refused(409, f"job {b.ids[0]} is still waiting or running; cancel it first", busy=b.ids)
        if removed is None:
            raise Refused(404, f"there is no job '{job_id}'")
        return 200, {"removed": removed}

    def route(self, method: str, path: str, body: Optional[Dict[str, Any]],
              query: Optional[Dict[str, str]] = None) -> Tuple[int, Any]:
        if method == "GET":
            if path == "/health":
                return self.health()
            if path == "/styles":
                return 200, {"styles": service.list_styles()}
            if m := re.fullmatch(r"/styles/([a-z0-9][a-z0-9-]*)", path):
                try:
                    return 200, service.get_style(m[1])
                except service.NotFound:
                    raise Refused(404, f"there is no style '{m[1]}'")
            if m := re.fullmatch(r"/schema/(edit|style)", path):
                return 200, json.loads((EDIT_SCHEMA if m[1] == "edit" else STYLE_SCHEMA).read_text(encoding="utf-8"))
            if path == "/jobs":
                return 200, {"jobs": self.jobs.list()}
            if m := re.fullmatch(r"/jobs/([0-9a-f-]+)", path):
                try:
                    wait_s = min(MAX_WAIT_S, float((query or {}).get("wait_s") or 0))
                except ValueError:
                    raise Refused(400, f"'wait_s' must be a number of seconds, at most {MAX_WAIT_S:g}")
                job = self.jobs.wait(m[1], wait_s) if wait_s > 0 else self.jobs.get(m[1])
                if job is None:
                    raise Refused(404, f"there is no job '{m[1]}'")
                return 200, job
        elif method == "DELETE":
            if m := re.fullmatch(r"/jobs/([0-9a-f-]+)", path):
                return self.remove(m[1])
        elif method == "POST":
            if path == "/check":
                if not isinstance((body or {}).get("edit"), dict):
                    raise Refused(400, "the body needs an 'edit' object")
                return 200, service.check(body["edit"], style_id=body.get("style"), cfg=self.cfg)
            if path == "/jobs":
                return self.submit(body or {})
            if m := re.fullmatch(r"/jobs/([0-9a-f-]+)/cancel", path):
                job = self.jobs.cancel(m[1])
                if job is None:
                    raise Refused(404, f"there is no job '{m[1]}'")
                return 200, job
        raise Refused(404, f"nothing at {method} {path}")


def handler_for(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"citizen-cane/{config.VERSION}"

        def log_request(self, code: Any = "-", size: Any = "-") -> None:
            # Guaardvark polls /health every few seconds; a successful read
            # says nothing. Writes and every error are still logged.
            try:
                quiet = self.command in ("GET", "HEAD") and int(code) < 400
            except (TypeError, ValueError):
                quiet = False
            if not quiet:
                super().log_request(code, size)

        def _send(self, status: int, data: Any) -> None:
            raw = json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _addressed_here(self) -> bool:
            """True when the Host header names this machine's loopback or CANE_HOST, with or without a port."""
            host = (self.headers.get("Host") or "").strip().lower()
            if host.startswith("["):
                name, _, port = host.partition("]")
                name, port = name + "]", port[1:] if port.startswith(":") else port
            else:
                name, _, port = host.partition(":")
            if port and not port.isdigit():
                return False
            mine = app.cfg.host.strip().lower()
            return bool(name) and (name in LOOPBACK_HOSTS or name in (mine, f"[{mine}]"))

        def _handle(self, method: str) -> None:
            try:
                if not self._addressed_here():
                    self.close_connection = True   # whatever body came with it is never read
                    raise Refused(403, "this service answers only requests addressed to this machine "
                                       "(127.0.0.1, localhost or [::1])")
                body = None
                if method == "POST":
                    if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
                        raise Refused(415, "send application/json")
                    try:
                        n = int(self.headers.get("Content-Length") or 0)
                    except ValueError:
                        n = -1
                    if n < 0:  # read(-1) would wait for the client to hang up
                        raise Refused(400, "Content-Length must be a size in bytes")
                    if n > MAX_BODY:
                        raise Refused(413, f"the body is over {MAX_BODY >> 20} MB")
                    try:
                        body = json.loads(self.rfile.read(n) or b"{}")
                    except ValueError:
                        raise Refused(400, "the body is not JSON")
                    if not isinstance(body, dict):
                        raise Refused(400, "the body must be a JSON object")
                path, _, query = self.path.partition("?")
                status, data = app.route(method, path, body, dict(urllib.parse.parse_qsl(query)))
            except Refused as r:
                status, data = r.status, r.body
            except Exception as e:  # one bad request must not take the service down
                self.log_error("%s %s failed: %r", method, self.path, e)
                status, data = 500, {"error": f"{type(e).__name__}: {e}"}
            self._send(status, data)

        def do_GET(self) -> None:
            self._handle("GET")

        def do_POST(self) -> None:
            self._handle("POST")

        def do_DELETE(self) -> None:
            self._handle("DELETE")

    return Handler


def main() -> int:
    cfg = config.load()
    # The port first, the job table second: building the table ends what is left of old jobs,
    # which a second copy started by mistake must never do to the service that is running.
    try:
        httpd = ThreadingHTTPServer((cfg.host, cfg.port), BaseHTTPRequestHandler)
    except OSError as e:
        print(f"citizen-cane cannot listen on {cfg.host}:{cfg.port}: {e}", file=sys.stderr, flush=True)
        return 1
    try:
        httpd.RequestHandlerClass = handler_for(App(cfg))
    except InUse as e:
        httpd.server_close()
        print(f"citizen-cane did not start: {e}", file=sys.stderr, flush=True)
        return 1
    print(f"citizen-cane {config.VERSION} on http://{cfg.host}:{cfg.port}, output in {cfg.out_dir}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
