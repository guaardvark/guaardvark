"""Liveness consensus (B4) — reconcile STATIC reachability against RUNTIME hits.

Gemma4's three-signal model, with Gemini's hard caveat baked in: a runtime
tracing window that simply didn't span a rare handler must NEVER lead to an
auto-delete. So every finding this module emits is ADVISORY ONLY and its kind is
deliberately excluded from actions.DISPATCHABLE_KINDS.

Per-symbol consensus confidence:

    confidence = 0.6 * runtime + 0.3 * registry + 0.1 * static

where each term is 1.0 if the signal is present, else 0.0:
    runtime   — the symbol fired within the last N days (SymbolHit.last_fired_at)
    registry  — the symbol is in a live registry (tool_graph / route / task)
    static    — the symbol's module is statically active/auto-loaded or imported

Findings:
    RUNTIME_ZOMBIE        (HIGH-ish, NON-dispatchable) — static_reachability True
                          but NOT fired within N days. "The map says it's wired,
                          the runtime says it never runs." Advisory: a human
                          decides whether it's dead or just a rare handler.
                          LOW when the task is started only from a route
                          handler (dispatch_graph's ``started_by``): a task a
                          person starts by hand is idle until someone asks.
    CONTEXTUAL_DISCOVERY  (INFO) — fired at runtime but has no static importer.
                          The dispatch layer reached it; the static map missed it.
    HOT_PATH_SPIKE        (INFO, optional) — fired far more than its peers in the
                          window (a hot path worth knowing about).

    NEVER_FIRED           (INFO) — routes, tasks or tools the map knows that have
                          no recorded run at all. The three kinds above only
                          look at symbols that already have a row, and a row
                          is written the first time a symbol runs, so code
                          that never ran was invisible to them. This one
                          starts from the map: every route, Celery task and
                          registered tool, less the ones with a row. Reported
                          once per file, with how long hits have been
                          recorded, because "never" only means "not since
                          then". Tools also count calls in the MCP audit log.

Evidence on every finding carries the consensus detail so a reviewer can see the
math: {confidence, runtime, registry, static, last_fired_at, window_days}.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Iterable

from .core import Finding, FindingKind, Severity

# Default tracing window: a symbol that fired within this many days counts as
# "runtime-live". Wide on purpose — a narrow window manufactures zombies.
DEFAULT_WINDOW_DAYS = 30

# Consensus weights (Gemma4's model). Runtime dominates; static is a tiebreaker.
W_RUNTIME = 0.6
W_REGISTRY = 0.3
W_STATIC = 0.1

# Hot-path spike: fired at least this multiple of the median peer hit-count.
_HOT_PATH_MULTIPLE = 10
_HOT_PATH_MIN_HITS = 100


def _fired_within(last_fired_at, now: datetime, window_days: int) -> bool:
    if last_fired_at is None:
        return False
    if isinstance(last_fired_at, str):
        try:
            last_fired_at = datetime.fromisoformat(last_fired_at)
        except ValueError:
            return False
    if last_fired_at.tzinfo is not None and now.tzinfo is None:
        # SymbolHit.to_dict sends the time with its offset; compare as local wall time.
        last_fired_at = last_fired_at.astimezone().replace(tzinfo=None)
    return last_fired_at >= (now - timedelta(days=window_days))


def _registry_names(system_map: dict | Any) -> set[str]:
    """Pull the live-registry symbol identifiers from a system map dict.

    Registry-live = appears in the tool graph (registered tools), or is a known
    route/task. We accept either a SystemMap-like object or its to_dict() form.
    """
    if hasattr(system_map, "to_dict"):
        system_map = system_map.to_dict()
    names: set[str] = set()
    tg = (system_map or {}).get("tool_graph") or {}
    for entry in tg.get("registered_tools", []) or []:
        if isinstance(entry, dict) and entry.get("name"):
            names.add(str(entry["name"]))
            names.add(f"tool:{entry['name']}")
    for nm in tg.get("core_tools", []) or []:
        names.add(str(nm))
    # Routes (reachability graph) and their endpoints.
    reach = (system_map or {}).get("reachability") or {}
    for r in reach.get("routes", []) or []:
        fn = r.get("function")
        if fn:
            names.add(str(fn))
            names.add(f"route:{fn}")
    # Celery tasks the dispatch graph found registered.
    for t in (system_map or {}).get("celery_tasks") or []:
        if isinstance(t, dict) and t.get("name"):
            names.add(str(t["name"]))
            names.add(f"task:{t['name']}")
    return names


def _static_modules(system_map: dict | Any) -> set[str]:
    """Modules the static map considers active/auto-loaded or imported."""
    if hasattr(system_map, "to_dict"):
        system_map = system_map.to_dict()
    out: set[str] = set()
    node_meta = (system_map or {}).get("node_meta") or {}
    for mod, meta in node_meta.items():
        lifecycle = (meta or {}).get("lifecycle")
        importers = (meta or {}).get("importers") or 0
        if lifecycle in ("active", "auto-loaded") or importers > 0:
            out.add(mod)
    return out


def _hand_started_tasks(system_map: dict | Any) -> dict[str, list[str]]:
    """Task name -> the routes that start it, for tasks nothing else starts.

    A task on a schedule, started by other code, or with no start found is
    left out: going quiet means something there."""
    if hasattr(system_map, "to_dict"):
        system_map = system_map.to_dict()
    out: dict[str, list[str]] = {}
    for t in (system_map or {}).get("celery_tasks") or []:
        if isinstance(t, dict) and t.get("name") and t.get("started_by") == ["route"]:
            out[str(t["name"])] = list(t.get("start_routes") or [])
    return out


def compute_consensus(hit, registry_names: set[str], static_modules: set[str],
                      now: datetime, window_days: int) -> dict[str, Any]:
    """Compute the three-signal consensus for a single SymbolHit-like row.

    `hit` may be an ORM row or any object/dict exposing symbol_id, symbol_kind,
    display_name, module, last_fired_at, static_reachability, hit_count.
    """
    def _g(attr, default=None):
        if isinstance(hit, dict):
            return hit.get(attr, default)
        return getattr(hit, attr, default)

    last_fired_at = _g("last_fired_at")
    module = _g("module")
    display_name = _g("display_name")
    symbol_id = _g("symbol_id")
    static_reach = _g("static_reachability")

    runtime = 1.0 if _fired_within(last_fired_at, now, window_days) else 0.0
    registry = 1.0 if (
        (display_name and display_name in registry_names)
        or (symbol_id and symbol_id in registry_names)
    ) else 0.0
    static = 1.0 if (
        static_reach is True or (module and module in static_modules)
    ) else 0.0

    confidence = round(W_RUNTIME * runtime + W_REGISTRY * registry + W_STATIC * static, 4)
    lfa = last_fired_at.isoformat() if hasattr(last_fired_at, "isoformat") else last_fired_at
    return {
        "confidence": confidence,
        "runtime": runtime,
        "registry": registry,
        "static": static,
        "last_fired_at": lfa,
        "window_days": window_days,
    }


# Requests the route hook does not record (backend/app.py record_route_liveness).
_UNRECORDED_ROUTE_PREFIXES = ("/api/health", "/socket.io")


def _as_datetime(value) -> datetime | None:
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo is not None else value
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
        return parsed.astimezone().replace(tzinfo=None) if parsed.tzinfo is not None else parsed
    return None


def fired_symbols(hits: Iterable, mcp_tools: Iterable[str] = ()) -> dict[str, Any]:
    """What has a recorded run: ``routes`` as [module, function], ``tasks``
    and ``tools`` by name, and ``tracked_since``, the oldest time on any row
    (hits have been recorded at least that long)."""
    routes: set[tuple[str, str]] = set()
    tasks: set[str] = set()
    tools: set[str] = set(mcp_tools or ())
    oldest: datetime | None = None
    for h in hits:
        symbol_id = str(_get(h, "symbol_id") or "")
        kind = _get(h, "symbol_kind") or symbol_id.split(":", 1)[0]
        when = _as_datetime(_get(h, "last_fired_at"))
        if when is not None and (oldest is None or when < oldest):
            oldest = when
        if kind == "route":
            routes.add((str(_get(h, "module") or ""), symbol_id.rsplit(".", 1)[-1]))
        elif kind == "task":
            tasks.add(symbol_id.split(":", 1)[-1])
        elif kind == "tool":
            tools.add(symbol_id.split(":", 1)[-1])
    return {"routes": sorted([m, f] for m, f in routes), "tasks": sorted(tasks), "tools": sorted(tools),
            "tracked_since": oldest.isoformat() if oldest else None}


def never_fired(system_map: dict | Any, fired: dict, now: datetime | None = None) -> dict[str, Any]:
    """Findings and counts for the routes, tasks and tools the map knows that
    have no recorded run. Never raises."""
    now = now or datetime.now()
    findings: list[Finding] = []
    stats: dict[str, Any] = {}
    try:
        if hasattr(system_map, "to_dict"):
            system_map = system_map.to_dict()
        since = _as_datetime(fired.get("tracked_since"))
        days = max((now - since).days, 0) if since else 0
        span = f"in the {days} day(s) hits have been recorded" if since else "(no hits recorded yet)"
        fired_routes = {tuple(x) for x in fired.get("routes") or ()}
        fired_tasks = set(fired.get("tasks") or ())
        fired_tools = set(fired.get("tools") or ())
        common = {"tracked_since": fired.get("tracked_since"), "tracked_days": days}

        by_file: dict[str, list[dict]] = {}
        totals: dict[str, int] = {}
        seen: set[tuple[str, str]] = set()
        routes_known = routes_fired = 0
        for r in ((system_map or {}).get("reachability") or {}).get("routes") or []:
            if str(r.get("path", "")).startswith(_UNRECORDED_ROUTE_PREFIXES):
                continue
            key = (r["file"], r["function"])
            if key in seen:
                continue                      # one handler can serve several paths
            seen.add(key)
            routes_known += 1
            totals[r["file"]] = totals.get(r["file"], 0) + 1
            if (r["file"][:-3].replace("/", "."), r["function"]) in fired_routes:
                routes_fired += 1
            else:
                by_file.setdefault(r["file"], []).append(r)
        for file, idle in sorted(by_file.items()):
            total = totals[file]
            whole = len(idle) == total
            shown = "; ".join(f"{'/'.join(r['methods'])} {r['path']}" for r in idle[:3])
            more = f"; and {len(idle) - 3} more" if len(idle) > 3 else ""
            if total == 1:
                head = f"The one route handler in {file} has not run"
            elif whole:
                head = f"None of the {total} route handlers in {file} has run"
            else:
                head = f"{len(idle)} of the {total} route handlers in {file} have not run"
            findings.append(Finding(
                kind=FindingKind.NEVER_FIRED,
                severity=Severity.LOW if (whole and total >= 3 and days >= 14) else Severity.INFO,
                summary=f"{head} {span}: {shown}{more}",
                paths=[file],
                evidence={"key": f"routes:{file}", "symbol_id": f"never-fired:routes:{file}", "symbol_kind": "route", "total": total,
                          "never_fired": len(idle), **common,
                          "routes": [{"path": r["path"], "methods": r["methods"], "function": r["function"],
                                      "line": r["line"], "clients": sorted(r.get("clients") or {})}
                                     for r in idle]},
            ))

        tasks = [t for t in (system_map or {}).get("celery_tasks") or [] if isinstance(t, dict) and t.get("name")]
        idle_tasks: dict[str, list[dict]] = {}
        for t in tasks:
            if t["name"] not in fired_tasks:
                idle_tasks.setdefault(t.get("file") or "", []).append(t)
        for file, idle in sorted(idle_tasks.items()):
            names = ", ".join(t["name"] for t in idle[:4])
            more = f", and {len(idle) - 4} more" if len(idle) > 4 else ""
            findings.append(Finding(
                kind=FindingKind.NEVER_FIRED,
                severity=Severity.INFO,
                summary=f"{len(idle)} Celery task(s) in {file} have not run {span}: {names}{more}",
                paths=[file] if file else [],
                evidence={"key": f"tasks:{file}", "symbol_id": f"never-fired:tasks:{file}", "symbol_kind": "task", "never_fired": len(idle), **common,
                          "tasks": [{"name": t["name"], "function": t.get("function"),
                                     "started_by": t.get("started_by") or []} for t in idle]},
            ))

        tools = [t for t in ((system_map or {}).get("tool_graph") or {}).get("registered_tools") or []
                 if isinstance(t, dict) and t.get("name")]
        idle_tools: dict[str, list[dict]] = {}
        for t in tools:
            if t["name"] not in fired_tools:
                idle_tools.setdefault(t.get("file") or "", []).append(t)
        for file, idle in sorted(idle_tools.items()):
            names = ", ".join(t["name"] for t in idle[:5])
            more = f", and {len(idle) - 5} more" if len(idle) > 5 else ""
            findings.append(Finding(
                kind=FindingKind.NEVER_FIRED,
                severity=Severity.INFO,
                summary=f"{len(idle)} tool(s) in {file} have not been called {span}: {names}{more}",
                paths=[file] if file else [],
                evidence={"key": f"tools:{file}", "symbol_id": f"never-fired:tools:{file}", "symbol_kind": "tool", "never_fired": len(idle), **common,
                          "tools": [{"name": t["name"], "surface": t.get("surface"),
                                     "reach": t.get("reach") or []} for t in idle]},
            ))
        stats = {
            **common,
            "routes_known": routes_known, "routes_fired": routes_fired,
            "tasks_known": len(tasks), "tasks_fired": sum(1 for t in tasks if t["name"] in fired_tasks),
            "tools_known": len(tools), "tools_fired": sum(1 for t in tools if t["name"] in fired_tools),
            "never_fired_findings": len(findings),
        }
    except Exception as e:  # liveness never breaks the map
        stats["never_fired_error"] = str(e)
    return {"findings": findings, "stats": stats}


def analyze(hits: Iterable, system_map: dict | Any,
            window_days: int = DEFAULT_WINDOW_DAYS,
            now: datetime | None = None,
            mcp_tools: Iterable[str] = ()) -> dict[str, Any]:
    """Compute liveness-consensus findings from SymbolHit rows + the static map.

    Never raises. Returns {"findings": [...], "stats": {...}, "fired": {...}};
    ``fired`` is fired_symbols(), which the next map build counts as callers.
    ``mcp_tools`` are tool names called over MCP (they run in the MCP server's
    own process and are read from its audit log). The findings carry
    consensus detail in `evidence`. None of the emitted kinds are dispatchable.
    """
    now = now or datetime.now()
    findings: list[Finding] = []
    stats: dict[str, Any] = {
        "window_days": window_days,
        "symbols_examined": 0,
        "runtime_zombies": 0,
        "hand_started_idle": 0,
        "contextual_discoveries": 0,
        "hot_path_spikes": 0,
    }

    try:
        registry_names = _registry_names(system_map)
        static_modules = _static_modules(system_map)
        hand_started = _hand_started_tasks(system_map)

        hits = list(hits)
        # Hot-path baseline: median hit_count across the window.
        counts = sorted(int(_get(h, "hit_count", 0) or 0) for h in hits)
        median = counts[len(counts) // 2] if counts else 0

        for h in hits:
            stats["symbols_examined"] += 1
            consensus = compute_consensus(h, registry_names, static_modules, now, window_days)

            symbol_id = _get(h, "symbol_id")
            display_name = _get(h, "display_name") or symbol_id
            module = _get(h, "module")
            static_reach = _get(h, "static_reachability")
            hit_count = int(_get(h, "hit_count", 0) or 0)
            paths = [module.replace(".", "/") + ".py"] if module else []

            # RUNTIME_ZOMBIE: static map says reachable, runtime says never fired
            # in the window. A usage observation, not a defect: on an install
            # where a feature simply was not used, every one of its handlers
            # lands here. LOW, so it never outranks a real finding (rated HIGH,
            # these were the whole "most severe" list on 2026-11-29: 18 of 18
            # high findings on one machine, 43 of 43 on another). Never
            # dispatchable (a missed-window rare handler must not auto-delete).
            # One that waits for a person to start it is INFO.
            task_name = symbol_id[5:] if isinstance(symbol_id, str) and symbol_id.startswith("task:") else None
            if static_reach is True and consensus["runtime"] == 0.0 and task_name in hand_started:
                stats["hand_started_idle"] += 1
                start_routes = hand_started[task_name]
                via = f" ({', '.join(start_routes)})" if start_routes else ""
                findings.append(Finding(
                    kind=FindingKind.RUNTIME_ZOMBIE,
                    severity=Severity.INFO,
                    summary=(f"Started by hand{via} and not run in {window_days}d: "
                             f"{display_name}. Expected for a task that waits for a person"),
                    paths=paths,
                    evidence={"symbol_id": symbol_id, "started_by": "route",
                              "start_routes": start_routes, **consensus},
                ))
            elif static_reach is True and consensus["runtime"] == 0.0:
                stats["runtime_zombies"] += 1
                findings.append(Finding(
                    kind=FindingKind.RUNTIME_ZOMBIE,
                    severity=Severity.LOW,
                    summary=(f"Statically reachable but not fired in {window_days}d: "
                             f"{display_name} — verify it's not a rare handler before acting"),
                    paths=paths,
                    evidence={"symbol_id": symbol_id, **consensus},
                ))

            # CONTEXTUAL_DISCOVERY: fired at runtime but the static map has no
            # importer / inactive module. The dispatch layer reached it.
            elif consensus["runtime"] == 1.0 and consensus["static"] == 0.0:
                stats["contextual_discoveries"] += 1
                findings.append(Finding(
                    kind=FindingKind.CONTEXTUAL_DISCOVERY,
                    severity=Severity.INFO,
                    summary=(f"Fired at runtime but no static importer: "
                             f"{display_name} (reached via dynamic dispatch)"),
                    paths=paths,
                    evidence={"symbol_id": symbol_id, **consensus},
                ))

            # HOT_PATH_SPIKE (optional): fired far above the peer median.
            if (hit_count >= _HOT_PATH_MIN_HITS and median > 0
                    and hit_count >= median * _HOT_PATH_MULTIPLE):
                stats["hot_path_spikes"] += 1
                findings.append(Finding(
                    kind=FindingKind.HOT_PATH_SPIKE,
                    severity=Severity.INFO,
                    summary=(f"Hot path: {display_name} fired {hit_count}× "
                             f"(≥{_HOT_PATH_MULTIPLE}× the median of {median})"),
                    paths=paths,
                    evidence={"symbol_id": symbol_id, "hit_count": hit_count,
                              "median": median, **consensus},
                ))

    except Exception as e:  # belt-and-suspenders: liveness never breaks the map
        stats["error"] = str(e)

    fired: dict[str, Any] = {}
    try:
        fired = fired_symbols(hits if isinstance(hits, list) else [], mcp_tools)
        idle = never_fired(system_map, fired, now)
        findings.extend(idle["findings"])
        stats.update(idle["stats"])
    except Exception as e:
        stats["never_fired_error"] = str(e)
    return {"findings": findings, "stats": stats, "fired": fired}


def _get(obj, attr, default=None):
    if isinstance(obj, dict):
        return obj.get(attr, default)
    return getattr(obj, attr, default)
