"""A2 tests: ${BASE_URL} / template-literal / apiClient caller resolution.

On-disk fake repo. Verifies a resolved caller matches a real route (no ghost)
and an unmatched ${BASE_URL} path is flagged as a ghost caller.
"""
from pathlib import Path

import pytest

from backend.services.system_mapper import reachability
from backend.services.system_mapper.core import FindingKind


def _write(p: Path, text: str = "") -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def _fake_repo(tmp_path: Path) -> Path:
    _write(
        tmp_path / "frontend" / "src" / "api" / "apiClient.js",
        'export const BASE_URL = (import.meta.env.VITE_API_BASE_URL || "/api")'
        '.replace(/\\/$/, "");\n',
    )
    # A service that calls a real route and a ghost route via ${BASE_URL}.
    _write(
        tmp_path / "frontend" / "src" / "api" / "widgetService.js",
        "import { BASE_URL } from './apiClient';\n"
        "export const getWidgets = () => fetch(`${BASE_URL}/widgets`);\n"
        "export const getGhost = () => fetch(`${BASE_URL}/ghost`);\n",
    )
    # Backend blueprint mounting /widgets under /api (route exists).
    _write(
        tmp_path / "backend" / "api" / "widgets_api.py",
        "from flask import Blueprint\n"
        "bp = Blueprint('widgets', __name__, url_prefix='/api')\n"
        "@bp.route('/widgets', methods=['GET'])\n"
        "def list_widgets():\n    return {}\n",
    )
    return tmp_path


def test_base_url_default_read(tmp_path):
    _fake_repo(tmp_path)
    assert reachability._read_base_url_default(tmp_path) == "/api"


def test_base_url_missing_defaults_to_api(tmp_path):
    assert reachability._read_base_url_default(tmp_path) == "/api"


def test_resolve_js_url():
    assert reachability._resolve_js_url("${BASE_URL}/widgets", "/api") == "/api/widgets"
    # double /api/api collapses
    assert reachability._resolve_js_url("${BASE_URL}/api/x", "/api") == "/api/x"
    # other ${VAR} preserved for later normalization
    assert reachability._resolve_js_url("${BASE_URL}/u/${id}", "/api") == "/api/u/${id}"


def test_base_url_caller_resolves_no_ghost(tmp_path):
    root = _fake_repo(tmp_path)
    result = reachability.analyze(root)
    ghosts = {r["path"] for f in result["findings"] if f.kind == FindingKind.GHOST_ENDPOINT
              for r in f.evidence["routes"]}
    # /api/widgets has a resolved caller → not a ghost endpoint
    assert "/api/widgets" not in ghosts


def test_ghost_caller_for_unmatched_base_url_path(tmp_path):
    root = _fake_repo(tmp_path)
    result = reachability.analyze(root)
    ghost_callers = {f.evidence.get("path") for f in result["findings"]
                     if f.kind == FindingKind.GHOST_API_CALLER}
    assert "/api/ghost" in ghost_callers


def _blueprint(root, name, prefix, routes):
    body = (f"from flask import Blueprint\nbp = Blueprint('{name}', __name__, url_prefix='{prefix}')\n")
    for i, (path, methods) in enumerate(routes):
        body += f"@bp.route('{path}', methods={methods!r})\ndef h{i}():\n    return {{}}\n"
    p = root / "backend" / "api" / f"{name}_api.py"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body)


def _prefix_findings(root):
    result = reachability.analyze(root)
    return result, [f for f in result["findings"] if f.kind == FindingKind.URL_PREFIX_COLLISION]


def test_files_sharing_a_prefix_without_a_common_url_are_not_a_collision(tmp_path):
    _blueprint(tmp_path, "meta", "/api/meta", [("/status", ["GET"]), ("/jobs/<job_id>", ["DELETE"])])
    _blueprint(tmp_path, "cache", "/api/meta", [("/clear", ["POST"]), ("/jobs/active", ["GET"])])
    result, found = _prefix_findings(tmp_path)
    assert found == []
    assert result["stats"]["shared_prefixes"] == 1
    assert result["stats"]["prefix_collisions"] == 0


def test_a_variable_route_matching_another_files_fixed_path_is_a_collision(tmp_path):
    _blueprint(tmp_path, "docs", "/api/docs", [("/<doc_id>", ["GET"])])
    _blueprint(tmp_path, "query", "/api/docs", [("/search", ["GET"])])
    _result, found = _prefix_findings(tmp_path)
    assert len(found) == 1
    assert found[0].evidence["key"] == "/api/docs"
    assert sorted(found[0].paths) == ["backend/api/docs_api.py", "backend/api/query_api.py"]


def test_a_folder_with_its_own_handler_beside_a_catch_all_is_not_a_collision(tmp_path):
    _blueprint(tmp_path, "files", "/api/files", [("/raw/<path:name>", ["GET"])])
    _blueprint(tmp_path, "ops", "/api/files", [("/raw/thumb/<file_id>", ["GET"]), ("/list", ["GET"])])
    _result, found = _prefix_findings(tmp_path)
    assert found == []


def test_a_first_handler_that_hands_over_what_it_does_not_serve_is_not_a_collision(tmp_path):
    _blueprint(tmp_path, "details", "/api/outputs", [("/<filename>", ["GET"])])
    _blueprint(tmp_path, "download", "/api/outputs", [("/<path:filename>", ["GET"])])
    assert len(_prefix_findings(tmp_path)[1]) == 1
    first = tmp_path / "backend" / "api" / "details_api.py"
    second = tmp_path / "backend" / "api" / "download_api.py"
    second.write_text(second.read_text().replace("def h0", "def send_it"))
    first.write_text(first.read_text().replace(
        "    return {}", "    if True:\n        from backend.api.download_api import send_it\n        return send_it()\n    return {}"))
    assert _prefix_findings(tmp_path)[1] == []


@pytest.mark.parametrize("body,settled", [
    # Everything it does not serve goes on to the other handler.
    ("    if '..' in name or '/' in name:\n        abort(400)\n    if not name.endswith('.json'):\n        return send_it(name)\n    return {}\n", True),
    ("    try:\n        path = contained(name)\n    except ValueError:\n        abort(403)\n    return send_it(name)\n", True),
    # It hands over addresses it never gets, and still refuses the ones it does.
    ("    if '/' in name or '..' in name:\n        return send_it(name)\n    if not name.endswith('.json'):\n        abort(400)\n    return {}\n", False),
    ("    if not name.endswith('.json'):\n        return send_it(name)\n    if not exists(name):\n        abort(404)\n    return {}\n", False),
    ("    if name.startswith('x'):\n        return send_it(name)\n    return {'error': 'no'}, 404\n", False),
    # Only says so.
    ("    # return send_it(name)\n    return {}\n", False),
    ("    \"\"\"Should return send_it(name).\"\"\"\n    return {}\n", False),
])
def test_a_hand_over_counts_only_when_nothing_else_is_turned_away(tmp_path, body, settled):
    _blueprint(tmp_path, "details", "/api/outputs", [("/<name>", ["GET"])])
    _blueprint(tmp_path, "download", "/api/outputs", [("/<path:name>", ["GET"])])
    first = tmp_path / "backend" / "api" / "details_api.py"
    second = tmp_path / "backend" / "api" / "download_api.py"
    second.write_text(second.read_text().replace("def h0", "def send_it"))
    first.write_text(first.read_text().replace("def h0():\n    return {}\n", "def h0(name):\n" + body))
    assert (_prefix_findings(tmp_path)[1] == []) is settled


def test_tree_without_frontend_sources_reports_no_ghosts(tmp_path):
    # The backend container of a Docker install: routes, no frontend/src.
    _write(
        tmp_path / "backend" / "api" / "widgets_api.py",
        "from flask import Blueprint\n"
        "bp = Blueprint('widgets', __name__, url_prefix='/api')\n"
        "@bp.route('/widgets', methods=['GET'])\n"
        "def list_widgets():\n    return {}\n",
    )
    result = reachability.analyze(tmp_path)
    kinds = [f.kind for f in result["findings"]]
    assert FindingKind.GHOST_ENDPOINT not in kinds
    assert FindingKind.GHOST_API_CALLER not in kinds
    assert kinds.count(FindingKind.FRONTEND_NOT_MAPPED) == 1
    assert result["stats"]["frontend_sources"] is False
    assert result["stats"]["ghost_endpoints_total"] == 0
    assert result["stats"]["backend_routes"] == 1
    assert result["graph"]["frontend_sources"] is False


def test_tree_with_frontend_sources_has_no_not_mapped_note(tmp_path):
    result = reachability.analyze(_fake_repo(tmp_path))
    assert result["stats"]["frontend_sources"] is True
    assert not [f for f in result["findings"] if f.kind == FindingKind.FRONTEND_NOT_MAPPED]


def _findings(root, kind):
    return [f for f in reachability.analyze(root)["findings"] if f.kind == kind]


def test_a_one_segment_rule_and_a_path_tail_rule_are_an_overlap_not_the_same_rule(tmp_path):
    _blueprint(tmp_path, "details", "/api/outputs", [("/<filename>", ["GET"])])
    _blueprint(tmp_path, "download", "/api/outputs", [("/<path:filename>", ["GET"])])
    assert _findings(tmp_path, FindingKind.URL_PATH_COLLISION) == []
    [overlap] = _findings(tmp_path, FindingKind.URL_PREFIX_COLLISION)
    assert "/<filename> is tried before /api/outputs/<path:filename>" in overlap.summary


def test_the_same_rule_under_two_variable_names_is_a_collision_naming_both_handlers(tmp_path):
    _blueprint(tmp_path, "one", "/api/things", [("/<thing_id>", ["GET"])])
    _blueprint(tmp_path, "two", "/api/things", [("/<name>", ["GET"])])
    [same] = _findings(tmp_path, FindingKind.URL_PATH_COLLISION)
    assert [r.split(":")[0] for r in same.evidence["routes"]] == ["backend/api/one_api.py", "backend/api/two_api.py"]


def test_an_extensions_routes_serve_the_interface(tmp_path):
    _fake_repo(tmp_path)
    for ext in ("lab", "_template"):
        api = tmp_path / "extensions" / ext / "api"
        api.mkdir(parents=True)
        (api / "x_api.py").write_text(
            f"from flask import Blueprint\nbp = Blueprint('{ext}', __name__, url_prefix='/api/{ext.strip('_')}')\n"
            "@bp.route('/jobs')\ndef jobs():\n    return {}\n")
    (tmp_path / "frontend" / "src" / "api" / "lab.js").write_text(
        "import { BASE_URL } from './apiClient';\n"
        "export const a = () => fetch(`${BASE_URL}/lab/jobs`);\nexport const b = () => fetch(`${BASE_URL}/template/jobs`);\n")
    ghosts = {f.evidence["path"] for f in _findings(tmp_path, FindingKind.GHOST_API_CALLER)}
    assert "/api/lab/jobs" not in ghosts and "/api/template/jobs" in ghosts


def test_a_segment_picked_from_a_table_calls_the_routes_in_it(tmp_path):
    _fake_repo(tmp_path)
    for name in ("song", "film"):
        _blueprint(tmp_path, name, f"/api/{name}", [("/check", ["POST"]), ("/<int:pid>/list", ["GET"])])
    (tmp_path / "frontend" / "src" / "api" / "kinds.js").write_text(
        "import { BASE_URL } from './apiClient';\n"
        "const KINDS = {\n  a: \"song\",\n  b: \"film\",\n};\nconst LISTS = { a: [\"song\", 1], b: [\"lost\", 2] };\n"
        "export const check = (kind) => fetch(`${BASE_URL}/${KINDS[kind]}/check`);\n"
        "export const list = (kind, id) => {\n  const [route, n] = LISTS[kind];\n"
        "  return fetch(`${BASE_URL}/${route}/${id}/list`);\n};\n")
    ghosts = {f.evidence["path"] for f in _findings(tmp_path, FindingKind.GHOST_API_CALLER)}
    assert ghosts == {"/api/ghost", "/api/lost/<param>/list"}
