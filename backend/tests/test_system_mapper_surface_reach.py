"""Surface reach, route clients, never-fired liveness and duplicate code.

Pure logic on a small repository written to tmp_path: no database, no app.
"""
from datetime import datetime, timedelta

from backend.services.system_mapper import codebase_map, liveness
from backend.services.system_mapper.core import FindingKind


def _write(p, text=""):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


_API = '''from flask import Blueprint
from backend.services import used_svc, stranded_svc

bp = Blueprint("things", __name__, url_prefix="/api/things")


@bp.route("/list", methods=["GET"])
def list_things():
    return used_svc.fetch()


@bp.route("/orphan", methods=["POST"])
def orphan():
    return stranded_svc.rebuild()


@bp.route("/from-cli", methods=["GET"])
def from_cli():
    return used_svc.fetch()


@bp.route("/from-phone/<int:thing_id>", methods=["GET"])
def from_phone(thing_id):
    return used_svc.fetch()


@bp.route("/helper/run", methods=["POST"])
def helper_run():
    return used_svc.fetch()
'''

_COPY = '''def _summarize(rows, limit):
    total = 0
    kept = []
    for row in rows:
        if row.get("skip"):
            continue
        total += row.get("size", 0)
        kept.append(row["name"])
        if len(kept) >= limit:
            break
    return {"total": total, "names": kept}
'''


def _repo(root):
    _write(root / "start.sh", "python -m backend.app\n")
    _write(root / "backend" / "app.py",
           "from backend.api import things_api\n\napp = object()\n")
    _write(root / "backend" / "api" / "things_api.py", _API)
    _write(root / "backend" / "services" / "used_svc.py",
           "def fetch():\n    return _shape([1])\n\n\ndef _shape(rows):\n    return list(rows)\n\n\n"
           "def never_called():\n    return 1\n")
    _write(root / "backend" / "services" / "stranded_svc.py",
           "def rebuild():\n    return _deep()\n\n\ndef _deep():\n    return 2\n")
    _write(root / "backend" / "services" / "orphan_svc.py", "def lost():\n    return 3\n")
    _write(root / "backend" / "services" / "report_a.py", _COPY)
    _write(root / "backend" / "services" / "report_b.py",
           _COPY.replace("rows", "items").replace("kept", "seen").replace('"skip"', '"hidden"'))
    _write(root / "frontend" / "index.html", '<script type="module" src="/src/main.jsx"></script>\n')
    _write(root / "frontend" / "src" / "main.jsx", "import './api/thingService';\n")
    _write(root / "frontend" / "src" / "api" / "thingService.js",
           "const BASE = '/api/things';\n"
           "const post = (path, body) => fetch(`${BASE}${path}`, { method: 'POST', body });\n"
           "export const listThings = () => fetch('/api/things/list');\n"
           "export const runHelper = () => post('/helper/run', {});\n")
    _write(root / "frontend" / "src" / "api" / "deadService.js",
           "export const callOrphan = () => fetch('/api/things/orphan', { method: 'POST' });\n")
    _write(root / "cli" / "tool" / "commands.py",
           "import requests\n\n\ndef things(base):\n    return requests.get(f\"{base}/api/things/from-cli\")\n")
    _write(root / "mobile" / "app" / "Things.kt",
           'fun load(id: Int) = client.get("/api/things/from-phone/$id")\n')
    return root


def _clients(smap):
    return {r["path"]: r["clients"] for r in smap.reachability["routes"]}


def test_routes_know_every_kind_of_client(tmp_path):
    smap = codebase_map(_repo(tmp_path))
    clients = _clients(smap)
    assert "frontend" in clients["/api/things/list"]
    assert "cli" in clients["/api/things/from-cli"]
    assert "mobile" in clients["/api/things/from-phone/<int:thing_id>"]
    # The path is passed to a helper that prepends the prefix.
    assert "frontend" in clients["/api/things/helper/run"]


def test_a_caller_in_a_file_the_app_never_loads_is_not_a_client(tmp_path):
    smap = codebase_map(_repo(tmp_path))
    route = next(r for r in smap.reachability["routes"] if r["path"] == "/api/things/orphan")
    assert route["clients"] == {}
    assert "frontend file the app never loads" in route["named_in"]
    ghosts = [f for f in smap.findings if f.kind == FindingKind.GHOST_ENDPOINT]
    assert [r["path"] for f in ghosts for r in f.evidence["routes"]] == ["/api/things/orphan"]


def test_a_route_that_ran_counts_as_called(tmp_path):
    fired = {"routes": [["backend.api.things_api", "orphan"]]}
    smap = codebase_map(_repo(tmp_path), fired=fired)
    route = next(r for r in smap.reachability["routes"] if r["path"] == "/api/things/orphan")
    assert "runtime" in route["clients"]
    assert not [f for f in smap.findings if f.kind == FindingKind.GHOST_ENDPOINT]
    assert smap.surface_reach["files"]["backend/services/stranded_svc.py"]["lines"].get("ghost") is None


def test_definitions_are_tiered_from_real_surfaces(tmp_path):
    smap = codebase_map(_repo(tmp_path))
    files = smap.surface_reach["files"]
    used = {u[0]: u[2] for u in files["backend/services/used_svc.py"]["unreached"]}
    assert used == {"never_called": "none"}          # fetch and _shape are reached
    stranded = {u[0]: u[2] for u in files["backend/services/stranded_svc.py"]["unreached"]}
    assert stranded == {"rebuild": "ghost", "_deep": "ghost"}
    assert files["backend/services/orphan_svc.py"]["module"] == "none"
    assert smap.node_meta["backend.services.stranded_svc"]["reach"].get("ghost")


def test_frontend_files_and_exports_nothing_loads(tmp_path):
    smap = codebase_map(_repo(tmp_path))
    front = smap.surface_reach["frontend"]
    assert front["unloaded"] == ["frontend/src/api/deadService.js"]
    assert front["unused_exports"]["frontend/src/api/thingService.js"] == ["listThings", "runHelper"]


def test_copied_function_bodies_are_found(tmp_path):
    smap = codebase_map(_repo(tmp_path))
    clones = smap.duplicates["clones"]
    assert len(clones) == 1
    assert {m["file"] for m in clones[0]["members"]} == {
        "backend/services/report_a.py", "backend/services/report_b.py"}
    assert any(f.kind == FindingKind.DUPLICATE_CODE for f in smap.findings)


def test_never_fired_starts_from_the_map_not_from_the_hits(tmp_path):
    smap = codebase_map(_repo(tmp_path)).to_dict()
    now = datetime(2026, 12, 17, 12, 0, 0)
    hits = [{"symbol_id": "route:things.things.list_things", "symbol_kind": "route",
             "display_name": "things.list_things", "module": "backend.api.things_api",
             "hit_count": 4, "last_fired_at": now - timedelta(days=6), "static_reachability": True}]
    result = liveness.analyze(hits, smap, now=now)
    assert result["stats"]["routes_known"] == 5
    assert result["stats"]["routes_fired"] == 1
    assert result["stats"]["tracked_days"] == 6
    idle = [f for f in result["findings"] if f.kind == FindingKind.NEVER_FIRED]
    assert len(idle) == 1
    assert {r["function"] for r in idle[0].evidence["routes"]} == {
        "orphan", "from_cli", "from_phone", "helper_run"}
    assert result["fired"]["routes"] == [["backend.api.things_api", "list_things"]]
