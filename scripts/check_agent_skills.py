#!/usr/bin/env python3
"""
Check the agent skills in .agents/skills/ against the code they describe.

A skill is a promise that a tool or a route exists. This reads the source
without importing the backend, so it runs anywhere, and fails when:

  * a SKILL.md front matter is missing `name` or `description`, the name is
    not its folder's name, or the description is over 1024 characters or
    holds an XML-like tag;
  * a skill names a REST route no blueprint declares;
  * a skill names an MCP tool no tool class registers;
  * a skill folder is missing from one of the lists that route agents to it
    (the setup skill, the skills README, AGENTS.md, AGENT_GUIDE.md, the
    Antigravity plugin's rules), or the Antigravity plugin does not link it;
  * a tool in one of the MCP server's toolsets is named by no skill, or is
    missing from the tool index in AGENTS.md or the Antigravity plugin's rules.

Usage:
    python3 scripts/check_agent_skills.py            # exit 1 on any problem
    python3 scripts/check_agent_skills.py --routes   # also print every route found per skill
"""
import argparse
import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / ".agents" / "skills"
ROUTERS = {
    "setup skill": SKILLS / "setup" / "SKILL.md",
    "skills README": SKILLS / "README.md",
    "AGENTS.md": ROOT / "AGENTS.md",
    "AGENT_GUIDE.md": ROOT / "AGENT_GUIDE.md",
    "Antigravity plugin rules": ROOT / ".agents" / "plugins" / "guaardvark" / "rules" / "AGENTS.md",
}
# The lists that must name every tool in a toolset, not only route to the skills.
TOOL_INDEXES = ("AGENTS.md", "Antigravity plugin rules")
MAX_DESCRIPTION = 1024

# Route prefixes a skill may name that are served outside backend/api
# (a plugin's own service behind the backend's proxy).
EXTERNAL_PREFIXES = (
    "/api/mcbeak",  # Mr. McBeak, an extension in its own repository
)

# Tools registered for Guaardvark's chat that the MCP server does not offer by
# default; a skill may name them, none has to. Categories come from
# DEFAULT_DENY_CATEGORIES in backend/mcp/config.py.
VERBS = (
    "generate", "edit", "outpaint", "inpaint", "remove", "get", "search", "read", "list", "save",
    "update", "delete", "start", "cancel", "make", "bridge", "render", "revise", "analyze",
    "schedule", "scheduled", "inspect", "map", "swarm", "outreach", "request", "web", "fetch",
    "index", "process", "summarize", "find", "media", "gui", "app", "clipboard", "check", "verify",
    "recall", "self", "system", "long", "ask", "submit", "agent",
)
# Backticked words shaped like a tool name that are request fields or ids.
NOT_TOOLS = {
    "get_started", "read_only", "save_recipe", "list_all", "delete_files", "save_to_disk",
    "search_type", "start_image", "start_line", "start_s", "media_id", "app_name",
    "request_id", "index_name", "web_search_enabled", "update_available", "remove_bg",
    "generate_samples", "process_name", "render_mp4", "long_take", "bridge_id", "bridge_url", "agent_tasks", "agent_task", "agent_control", "agent_mode_start", "agent_mode_stop",
}


def front_matter(text):
    """(fields, problem) from a SKILL.md's YAML front matter, folded scalars included."""
    if not text.startswith("---\n"):
        return {}, "no front matter"
    end = text.find("\n---", 4)
    if end < 0:
        return {}, "front matter is not closed"
    fields, key = {}, None
    for line in text[4:end].splitlines():
        m = re.match(r"^([A-Za-z_-]+):\s*(.*)$", line)
        if m:
            key = m.group(1)
            value = m.group(2).strip()
            fields[key] = "" if value in (">-", ">", "|", "|-") else value.strip("'\"")
        elif key and line.startswith(" "):
            fields[key] = (fields[key] + " " + line.strip()).strip()
    return fields, None


def declared_routes():
    """Every (methods, path) a blueprint under backend/ declares, read from source."""
    routes = []
    for path in list((ROOT / "backend").rglob("*.py")) + list((ROOT / "plugins").rglob("*.py")):
        if "tests" in path.parts or "node_modules" in path.parts or "venv" in path.parts:
            continue
        try:
            text = path.read_text(errors="replace")
        except OSError:
            continue
        if "Blueprint(" not in text and "@app.route(" not in text:
            continue
        # Routes declared on the Flask app itself carry no prefix.
        prefixes = {"app": ""} if "@app.route(" in text else {}
        for m in re.finditer(r"^(\w+)\s*=\s*Blueprint\((.*?)\)\s*$", text, re.M | re.S):
            p = re.search(r"url_prefix\s*=\s*[\"']([^\"']*)[\"']", m.group(2))
            prefixes[m.group(1)] = p.group(1) if p else ""
        for m in re.finditer(
                r"^@(\w+)\.(route|get|post|put|patch|delete)\(\s*[\"']([^\"']*)[\"']([^\n]*)", text, re.M):
            bp, kind, rule, rest = m.groups()
            if bp not in prefixes:
                continue
            if kind == "route":
                found = re.search(r"methods\s*=\s*[\[(]([^\])]*)", rest)
                methods = set(re.findall(r"[A-Z]+", found.group(1))) if found else {"GET"}
            else:
                methods = {kind.upper()}
            routes.append((methods, (prefixes[bp] + rule).rstrip("/") or "/"))
    return routes


def rule_regex(rule):
    """A Flask rule as a regex over a skill's spelling of it: <x> matches any one segment."""
    out = []
    for part in re.split(r"(<[^>]+>)", rule):
        if part.startswith("<path:"):
            out.append(r".+")
        elif part.startswith("<"):
            out.append(r"[^/]+")
        else:
            out.append(re.escape(part))
    return re.compile("^" + "".join(out) + "$")


def skill_routes(text):
    """Route paths a skill names: /api/... and the /models/... shorthand resolved by the caller."""
    paths = set()
    for m in re.finditer(r"(?<![\w.])(/api/[A-Za-z0-9_\-/<>${}.:]*[A-Za-z0-9_>}])", text):
        path = m.group(1)
        if path.endswith("...") or "..." in path:
            continue
        paths.add(path)
    return paths


def normalize(path):
    """A skill's path with its placeholders ($ID, <id>, ${X}) turned into one-segment tokens."""
    path = re.sub(r"\$\{?[A-Za-z_]+\}?", "X", path)
    path = re.sub(r"<[^>/]+>", "X", path)
    return path.rstrip("/").rstrip(".")


def registered_tools():
    names = set()
    for path in (ROOT / "backend").rglob("*.py"):
        if "tests" in path.parts:
            continue
        try:
            text = path.read_text(errors="replace")
        except OSError:
            continue
        if "BaseTool" not in text and "ToolResult" not in text:
            continue
        names.update(re.findall(r"^\s+name\s*(?::\s*str\s*)?=\s*[\"']([a-z][a-z0-9_]+)[\"']\s*$", text, re.M))
    return names


def default_toolset_tools():
    """Tool names in the MCP server's named toolsets (backend/mcp/config.py), read with ast."""
    tree = ast.parse((ROOT / "backend" / "mcp" / "config.py").read_text())
    names = set()
    for node in ast.walk(tree):
        target = getattr(node, "target", None) or (getattr(node, "targets", [None])[0])
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and getattr(target, "id", "") == "TOOLSETS":
            for sub in ast.walk(node.value):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str) and re.fullmatch(r"[a-z0-9_]+", sub.value):
                    names.add(sub.value)
    return names


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--routes", action="store_true", help="print the routes each skill names")
    args = parser.parse_args()

    problems = []
    folders = sorted(p for p in SKILLS.iterdir() if (p / "SKILL.md").is_file())
    routes = declared_routes()
    compiled = [(methods, rule_regex(rule)) for methods, rule in routes]
    tools = registered_tools()
    toolset = default_toolset_tools()
    named_tools = set()
    tool_shape = re.compile(r"`((?:%s)_[a-z0-9_]+|codegen|scan|note)[`(]" % "|".join(VERBS))

    for folder in folders:
        text = (folder / "SKILL.md").read_text()
        name = folder.name
        fields, problem = front_matter(text)
        if problem:
            problems.append(f"{name}: {problem}")
            continue
        if fields.get("name") != name:
            problems.append(f"{name}: front matter name is {fields.get('name')!r}, the folder is {name!r}")
        description = fields.get("description", "")
        if not description:
            problems.append(f"{name}: no description")
        if len(description) > MAX_DESCRIPTION:
            problems.append(f"{name}: description is {len(description)} characters, the limit is {MAX_DESCRIPTION}")
        if re.search(r"<[A-Za-z/][^>]*>", description):
            problems.append(f"{name}: description holds an XML-like tag")

        found = sorted(skill_routes(text))
        if args.routes:
            print(f"{name}: {len(found)} route(s)")
        for path in found:
            norm = normalize(path)
            ok = any(rx.match(norm) for _, rx in compiled) or norm.startswith(EXTERNAL_PREFIXES or ("\0",))
            # A path that is the stem of declared routes ("/api/upscaling") is a pointer, not a call.
            stem = any(rule.startswith(norm + "/") for _, rule in routes)
            if args.routes:
                print(f"  {'ok  ' if ok else 'stem' if stem else 'MISS'} {path}")
            if not ok and not stem:
                problems.append(f"{name}: route {path} is declared by no blueprint")

        for tool in sorted(set(tool_shape.findall(text))):
            if tool in tools:
                named_tools.add(tool)
            elif tool not in NOT_TOOLS:
                problems.append(f"{name}: `{tool}` reads as a tool name and no tool registers it")

    names = [f.name for f in folders]
    for label, path in ROUTERS.items():
        text = path.read_text()
        for name in names:
            if name == "setup" and label == "setup skill":
                continue
            if not re.search(r"`%s`|\| %s \||/%s/SKILL\.md|\[%s\]" % ((re.escape(name),) * 4), text):
                problems.append(f"{label}: skill '{name}' is not listed")

    linked = ROOT / ".agents" / "plugins" / "guaardvark" / "skills"
    for name in names:
        if not (linked / name / "SKILL.md").is_file():
            problems.append(f"Antigravity plugin: skills/{name} does not link to the skill")

    for tool in sorted(toolset - named_tools):
        if tool in tools:
            problems.append(f"no skill names `{tool}`, which the MCP server offers in a toolset")

    for label in TOOL_INDEXES:
        text = ROUTERS[label].read_text()
        for tool in sorted(toolset & tools):
            if f"`{tool}`" not in text:
                problems.append(f"{label}: the tool index leaves out `{tool}`")

    for line in problems:
        print(f"FAIL  {line}")
    print(f"{len(folders)} skills, {len(routes)} declared routes, {len(tools)} registered tools, "
          f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
