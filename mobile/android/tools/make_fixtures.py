#!/usr/bin/env python3
"""Write the refusal fixtures of core/network's contract tests from the backend's own strings.

Reads the message templates and codes in backend/utils/auth_guard.py,
backend/utils/host_check.py and backend/utils/cross_site_guard.py with ast (no
import of the backend), formats them as the backend does for a machine named
MACHINE, and writes one JSON body per refusal into
core/network/src/test/resources/fixtures/. Run after any of those files change:

    python3 mobile/android/tools/make_fixtures.py
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "mobile" / "android" / "core" / "network" / "src" / "test" / "resources" / "fixtures"
MACHINE = "guaardvark-host"


def consts(rel: str, imported: dict[str, str] | None = None) -> dict[str, str]:
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    out: dict[str, str] = dict(imported or {})
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            try:
                value = ast.literal_eval(node.value)
            except ValueError:
                # f-strings with a module constant (cross_site_guard's message).
                if isinstance(node.value, ast.JoinedStr):
                    parts = []
                    for v in node.value.values:
                        if isinstance(v, ast.Constant):
                            parts.append(v.value)
                        elif isinstance(v, ast.FormattedValue) and isinstance(v.value, ast.Name):
                            parts.append(out.get(v.value.id, "{" + v.value.id + "}"))
                    value = "".join(parts)
                else:
                    continue
            if isinstance(value, str):
                out[node.targets[0].id] = value
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    guard = consts("backend/utils/auth_guard.py")
    bodies: dict[str, dict] = {}
    for name, (msg, code) in {
        "refusal_local_only": ("LOCAL_ONLY_MESSAGE", "LOCAL_ONLY_CODE"),
        "refusal_api_key_required": ("API_KEY_MESSAGE", "API_KEY_CODE"),
        "refusal_outside_local_network": ("OUTSIDE_NETWORK_MESSAGE", "OUTSIDE_NETWORK_CODE"),
        "refusal_runs_code_key_required": ("RUNS_CODE_MESSAGE", "RUNS_CODE_CODE"),
        "refusal_fleet_key_required": ("FLEET_MESSAGE", "FLEET_CODE"),
        "refusal_screenshot_link_invalid": ("SCREENSHOT_LINK_MESSAGE", "SCREENSHOT_LINK_CODE"),
    }.items():
        bodies[name] = {
            "error": guard[msg].format(machine=MACHINE),
            "code": guard[code],
            "credential_rejected": False,
            "machine": MACHINE,
        }
    rejected = dict(bodies["refusal_api_key_required"], credential_rejected=True)
    bodies["refusal_api_key_rejected"] = rejected

    host = consts("backend/utils/host_check.py")
    # host_check.refusal_message for Host "gx.example:5000" (a name the machine does not list).
    bodies["refusal_host_not_allowed"] = {
        "error": (
            "Refused: this Guaardvark does not answer to the name gx.example. If this machine "
            "is reached by that name, add http://gx.example:5000 to GUAARDVARK_CORS_ORIGINS in "
            ".env (comma-separated) and restart Guaardvark."
        ),
        "code": host["HOST_CODE"],
    }
    cross = consts("backend/utils/cross_site_guard.py", consts("backend/utils/cors_policy.py"))
    bodies["refusal_cross_site"] = {"error": cross["CROSS_SITE_MESSAGE"], "code": cross["CROSS_SITE_CODE"]}
    for name, body in bodies.items():
        (OUT / f"{name}.json").write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(bodies)} fixtures to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
