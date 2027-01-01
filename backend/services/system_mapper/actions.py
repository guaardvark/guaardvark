"""Action loop for system_mapper findings — turns analysis into work.

This is the difference between a read-only map and a useful tool. Findings can be:
  * ranked (high → info) and filtered,
  * dismissed (persisted, so acknowledged findings stop nagging across re-runs),
  * dispatched to the existing self-improvement agent (submit_directed_task)
    with a brief of what the map knows about it; a proposed fix is checked and
    staged as a PendingFix for human review, and how the run ended is kept in
    the ledger, so a finding is worked on once per version of its files.

No fabricated diffs live here — the mapper hands a real finding to the real fix
engine rather than pretending to auto-repair. Operates on the snapshot dict the
API already holds (findings carry a stable `id` from Finding.fingerprint()).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2, "info": 3}

# Finding kinds the agent can act on mechanically. Others (import cycles,
# over-coupling) need human architectural judgement and are surfaced but not
# pitched as one-click fixes.
#
# DELIBERATELY EXCLUDED — never add these:
#   * dead-symbol           — static dead-code is best-effort; a wrong call deletes
#                             real recovery logic (see dead_symbol.py docstring).
#   * runtime-zombie / contextual-discovery / hot-path-spike (B4 liveness kinds) —
#     these come from a RUNTIME TRACING WINDOW. A window that simply didn't span a
#     once-a-month handler must NEVER auto-delete it. Liveness findings are advisory
#     drift signals for a human, not auto-fix candidates. Adding them here would
#     turn a missed trace into a destructive prune. Keep them out, permanently.
DISPATCHABLE_KINDS = frozenset({
    "url-path-collision", "url-prefix-collision", "ghost-api-caller",
    "unwired-tool", "unregistered-tool", "backup-artifact",
})


def is_advisory(finding: dict) -> bool:
    """A usage observation from the runtime tracing window, not a defect."""
    from .store import LIVENESS_KINDS
    return finding.get("kind") in LIVENESS_KINDS


def advisory_reason(finding: dict) -> str | None:
    """Why a liveness finding is never handed to self-improvement, in words
    for the person who asked; None for any other finding."""
    if not is_advisory(finding):
        return None
    return (
        f"Finding {finding.get('id')} ({finding.get('kind')}) is a usage observation, not a defect: "
        f"{finding.get('summary')}. It records what ran on this machine in the tracing window; a "
        "feature nobody used here lately looks the same as dead code. There is nothing to fix, so "
        "it is not sent to self-improvement and no other tool should be used to send it. Tell the "
        "person that, and offer the findings marked dispatchable instead."
    )


def _store_dir() -> Path:
    from .store import cache_dir
    return cache_dir()


def _slug(root: str | Path) -> str:
    from .store import slug
    return slug(root)


def _dismissed_path(root: str | Path) -> Path:
    return _store_dir() / f"{_slug(root)}.dismissed.json"


def load_dismissed(root: str | Path) -> set[str]:
    p = _dismissed_path(root)
    if not p.is_file():
        return set()
    try:
        return set(json.loads(p.read_text()))
    except (json.JSONDecodeError, OSError):
        return set()


def dismiss(root: str | Path, finding_id: str) -> set[str]:
    from .store import write_json_atomic
    ids = load_dismissed(root)
    ids.add(finding_id)
    write_json_atomic(_dismissed_path(root), sorted(ids))
    return ids


def undismiss(root: str | Path, finding_id: str) -> set[str]:
    from .store import write_json_atomic
    ids = load_dismissed(root)
    ids.discard(finding_id)
    write_json_atomic(_dismissed_path(root), sorted(ids))
    return ids


# ── Dispatch ledger: a finding is handed to self-improvement once ────────────
#
# PendingFix rows do not carry the finding they came from, so the ledger
# records each dispatch (finding id, time, paths). A finding counts as open
# while a PendingFix created after its dispatch, for one of its files, is still
# proposed, triaged or approved, and for DISPATCH_GRACE_S after the dispatch
# while the run that will stage it may still be going.
DISPATCH_GRACE_S = 30 * 60
_OPEN_FIX_STATUSES = ("proposed", "triaged", "approved")


# What a finished run concluded, in the ledger entry's "outcome".
STAGED = "staged"          # a fix is waiting for (or went through) review
NO_CHANGE = "no_change"    # looked into; the code is right as it is, or the fix is not a code edit
NOT_SOLVED = "not_solved"  # every fix it tried failed its checks
OUTCOMES = frozenset({STAGED, NO_CHANGE, NOT_SOLVED})


def _dispatched_path(root: str | Path) -> Path:
    return _store_dir() / f"{_slug(root)}.dispatched.json"


def _load_ledger(root: str | Path) -> dict:
    p = _dispatched_path(root)
    try:
        data = json.loads(p.read_text())
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, ValueError, OSError):
        return {}


def record_dispatch(root: str | Path, finding: dict, info: dict | None = None) -> None:
    from .store import write_json_atomic
    import time as _time
    ledger = _load_ledger(root)
    ledger[finding.get("id")] = {"at": _time.time(), "paths": list(finding.get("paths") or [])[:10],
                                 **(info or {})}
    write_json_atomic(_dispatched_path(root), ledger)


def _file_hashes(root: str | Path, paths) -> dict[str, str | None]:
    import hashlib
    out: dict[str, str | None] = {}
    for rel in paths:
        try:
            out[rel] = hashlib.sha256((Path(root) / rel).read_bytes()).hexdigest()[:16]
        except OSError:
            out[rel] = None
    return out


def record_outcome(root: str | Path, finding: dict, outcome: str, reason: str = "",
                   run_id: int | None = None) -> None:
    """Keep how the run on ``finding`` ended, with its files as they were."""
    import time as _time
    entry = _load_ledger(root).get(finding.get("id")) or {}
    paths = list(finding.get("paths") or [])[:10]
    record_dispatch(root, finding, {
        **entry, "outcome": outcome, "reason": (reason or "")[:1500], "run_id": run_id,
        "finished": _time.time(), "files": _file_hashes(root, paths)})


def clear_dispatch(root: str | Path, finding: dict) -> None:
    """Forget a dispatch whose run ended without deciding anything, so the
    finding can be sent again at once."""
    from .store import write_json_atomic
    ledger = _load_ledger(root)
    if ledger.pop(finding.get("id"), None) is not None:
        write_json_atomic(_dispatched_path(root), ledger)


def last_outcome(root: str | Path, finding: dict, ledger: dict | None = None) -> dict | None:
    """How the last finished run on ``finding`` ended: {outcome, reason, run_id,
    finished, current}, or None. ``current`` is False once one of its files
    changed, which makes the finding worth another look."""
    entry = (_load_ledger(root) if ledger is None else ledger).get(finding.get("id")) or {}
    if entry.get("outcome") not in OUTCOMES:
        return None
    files = entry.get("files") or {}
    return {k: entry.get(k) for k in ("outcome", "reason", "run_id", "finished")} | {
        "current": files == _file_hashes(root, files)}


def waiting_findings(snapshot: dict, root: str | Path, severities=("high",)) -> list[dict]:
    """Findings self-improvement can take on now, worst first: of a kind it may
    fix, not dismissed, with no fix open, and not already looked into while
    their files are unchanged."""
    ledger = _load_ledger(root)
    out = []
    for finding in ranked_findings(snapshot, root):
        if not finding["dispatchable"] or finding.get("severity") not in severities:
            continue
        seen = last_outcome(root, finding, ledger)
        if (seen and seen["current"]) or open_dispatch(root, finding):
            continue
        out.append(finding)
    return out


def open_dispatch(root: str | Path, finding: dict) -> dict | None:
    """Why ``finding`` must not be dispatched again, or None when it may be:
    {"pending_fix_ids": [...]} for open PendingFix rows from its dispatch, or
    {"in_progress": seconds} while the dispatch is recent."""
    import time as _time
    from datetime import datetime

    entry = _load_ledger(root).get(finding.get("id"))
    if not entry:
        return None
    at = float(entry.get("at") or 0)
    paths = [p for p in (entry.get("paths") or finding.get("paths") or []) if p]
    try:
        from backend.models import PendingFix
        rows = PendingFix.query.filter(
            PendingFix.status.in_(_OPEN_FIX_STATUSES),
            PendingFix.created_at >= datetime.fromtimestamp(at),
        ).all()
        fid = str(finding.get("id"))
        ids = [r.id for r in rows
               if fid in (r.fix_description or "")
               or any((r.file_path or "").replace("\\", "/").endswith("/" + p) or r.file_path == p for p in paths)]
        if ids:
            return {"pending_fix_ids": ids}
    except Exception:
        pass  # no database here: fall back to the time window alone
    age = _time.time() - at
    if age < DISPATCH_GRACE_S and entry.get("outcome") not in OUTCOMES:
        return {"in_progress": int(age)}
    return None


def ranked_findings(snapshot: dict, root: str | Path,
                    include_dismissed: bool = False) -> list[dict]:
    """Findings sorted high → info, annotated with `dismissed` + `dispatchable`."""
    dismissed = load_dismissed(root)
    ledger = _load_ledger(root)
    out: list[dict] = []
    for d in snapshot.get("findings", []):
        is_dismissed = d.get("id") in dismissed
        if is_dismissed and not include_dismissed:
            continue
        out.append({
            **d,
            "dismissed": is_dismissed,
            "dispatchable": d.get("kind") in DISPATCHABLE_KINDS,
            "last_run": last_outcome(root, d, ledger) if d.get("id") in ledger else None,
        })
    out.sort(key=lambda d: (_SEVERITY_RANK.get(d.get("severity"), 9),
                            d.get("kind", ""), d.get("summary", "")))
    return out


def find_finding(snapshot: dict, finding_id: str) -> dict | None:
    for d in snapshot.get("findings", []):
        if d.get("id") == finding_id:
            return d
    return None


def mechanical_proposal(finding: dict, root: str | Path | None = None) -> dict[str, Any] | None:
    """An exact old/new text change derived from the finding's own evidence,
    for kinds whose remedy needs no judgment; staged as-is by
    submit_directed_task so no model is asked to invent it. None sends the
    finding to the agent.

    No kind qualifies today. The one that did, unwired-tool, appended the tool
    to CORE_TOOLS, which puts it in the prompt of every chat turn; a tool the
    chat cannot reach needs a person to choose the list, pin or route it
    belongs in."""
    return None


def dispatch_finding(finding: dict, priority: str = "medium", root: str | Path | None = None) -> dict[str, Any]:
    """Hand a finding to the self-improvement service as a directed task. A
    finding whose remedy is mechanical is staged as a PendingFix directly;
    the rest go to the agent, which investigates and proposes a fix. A
    finding already dispatched whose fix is still open is not sent again."""
    from backend.services.self_improvement_service import get_self_improvement_service
    if root is None:
        try:
            from backend.config import GUAARDVARK_ROOT
            root = GUAARDVARK_ROOT
        except Exception:
            root = Path(__file__).resolve().parents[3]
    held = open_dispatch(root, finding)
    if held:
        return {"success": False, "skipped": True, **held,
                "reason": _held_reason(finding, held)}
    svc = get_self_improvement_service()
    record_dispatch(root, finding)
    return svc.submit_directed_task(
        description=describe(finding),
        target_files=list(finding.get("paths") or []),
        priority=priority,
        proposal=mechanical_proposal(finding, root),
        finding=finding,
    )


def queue_finding(finding: dict, priority: str = "medium", root: str | Path | None = None) -> dict[str, Any]:
    """dispatch_finding on the task queue, where the run waits while a render
    or a training job holds the graphics card."""
    from backend.celery_app import celery
    if root is None:
        from backend.config import GUAARDVARK_ROOT
        root = GUAARDVARK_ROOT
    held = open_dispatch(root, finding)
    if held:
        return {"success": False, "skipped": True, **held, "reason": _held_reason(finding, held)}
    from backend.services.self_improvement_service import get_self_improvement_service
    ready = get_self_improvement_service().dispatch_precheck()
    if not ready["ok"]:
        return {"success": False, "skipped": True, "reason": ready["reason"]}
    task = celery.send_task("self_improvement.run_directed_async", kwargs={
        "task_description": describe(finding), "target_files": list(finding.get("paths") or []),
        "priority": priority, "proposal": mechanical_proposal(finding, root), "finding": finding})
    record_dispatch(root, finding, {"task_id": getattr(task, "id", None)})
    return {"success": True, "queued": True, "task_id": getattr(task, "id", None), "message": (
        "Self-improvement looks into it in the background. A fix that passes its checks appears under Pending "
        "fixes on the Self-Improvement page; what it concluded shows beside the finding on the System Map page.")}


def _held_reason(finding: dict, held: dict) -> str:
    if held.get("pending_fix_ids"):
        ids = ", ".join(f"#{i}" for i in held["pending_fix_ids"])
        return (f"Finding {finding.get('id')} was already dispatched and PendingFix {ids} "
                "is still open; review it in Settings instead of dispatching again.")
    return (f"Finding {finding.get('id')} was dispatched {held.get('in_progress', 0)} s ago and its "
            "run may still be staging a fix.")


def describe(finding: dict) -> str:
    """Human/agent-readable task description from a finding dict."""
    ev = finding.get("evidence") or {}
    lines = [
        f"System-map finding {finding.get('id')} [{finding.get('kind')} · {finding.get('severity')}]: "
        f"{finding.get('summary')}"
    ]
    paths = finding.get("paths") or []
    if paths:
        lines.append("Affected files: " + ", ".join(paths))
    if ev:
        lines.append("Evidence: " + json.dumps(ev, default=str)[:600])
    lines.append(
        "Investigate and fix if appropriate. If this is intentional and no change "
        "is warranted, explain why instead of editing."
    )
    return "\n".join(lines)


# ── The brief: what the map knows about a finding, for the agent that works on it ──

# The code agent's prompt holds its task and only the latest tool result, so
# what it must weigh together (both handlers, who calls them, why a line is
# there) goes in the task. Characters; the small default models have an
# 8192-token window that also holds the tool result.
BRIEF_CHARS = 6000
_EXCERPT_LINES = 32

_GUIDANCE = {
    "url-path-collision": (
        "Two files register the same rule, so only the one registered first ever runs. Decide from the code "
        "which one callers rely on, and change or remove only the other."),
    "url-prefix-collision": (
        "Overlapping rules are normal when the one tried first serves every address it matches, or passes on "
        "what it does not serve. It is a defect only when the first one refuses an address the second would "
        "have served. If so, make the first hand that address on; never remove a route that has callers."),
    "ghost-api-caller": (
        "The interface calls an address the backend does not serve. If nothing uses the calling function, "
        "remove that function. If the address is a misspelling of a route that exists, correct it. If a "
        "control people can press depends on it, the missing route is a feature to build: say so and stop."),
}


def _excerpt(root: Path, rel: str, line: int, defs: list) -> str:
    """The function around ``line`` (or the lines around it), numbered."""
    try:
        lines = (root / rel).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    start, end = max(1, line - 6), min(len(lines), line + 14)
    around = [d for d in defs if d[0] <= line <= d[1]]
    if around:
        start, end = max(around, key=lambda d: d[0])
        while start > 1 and lines[start - 2].lstrip().startswith(("@", "//", "*", "/*", "#")):
            start -= 1
    end = min(end, start + _EXCERPT_LINES - 1, len(lines))
    return f"{rel}:{start}-{end}\n" + "\n".join(f"{n}: {lines[n - 1]}" for n in range(start, end + 1))


def _why_it_is_there(root: Path, rel: str, line: int) -> str:
    """Subject and first line of the commit that last touched the line; ""
    without git (a Docker install)."""
    import subprocess
    try:
        blame = subprocess.run(["git", "-C", str(root), "blame", "-l", "-L", f"{line},{line}", "HEAD", "--", rel],
                               capture_output=True, text=True, timeout=20)
        sha = blame.stdout.split(" ", 1)[0].lstrip("^")
        if blame.returncode or not sha:
            return ""
        shown = subprocess.run(["git", "-C", str(root), "show", "-s", "--format=%ad: %s. %b", "--date=short", sha],
                               capture_output=True, text=True, timeout=20)
        return " ".join(shown.stdout.split())[:400]
    except (OSError, subprocess.SubprocessError):
        return ""


def _refusals(root: Path, rel: str, line: int, defs: list) -> list[str]:
    """The conditions under which the handler at ``line`` refuses an address
    itself: each ``if`` that leads straight to an abort or an error status."""
    import re
    excerpt = _excerpt(root, rel, line, defs).splitlines()[1:]
    out = []
    for i, text in enumerate(excerpt):
        if re.search(r"\babort\(\s*4\d\d|\),\s*4\d\d\b", text):
            condition = next((t for t in reversed(excerpt[max(0, i - 3):i]) if re.match(r"\d+:\s*(?:el)?if\b", t)), "")
            if condition:
                out.append(f"{condition.strip()} -> {text.split(':', 1)[1].strip()}")
    return out


def _overlap_questions(finding: dict, root: Path, view) -> str:
    """For each overlapping pair, what the handler tried first turns away: the
    addresses to check against the handler that never gets them."""
    import re
    lines = []
    hand_over = ""
    for first, second in (finding.get("evidence") or {}).get("pairs") or []:
        m = re.match(r"(\S+?):(\d+) (\S+)", first)
        if not m:
            continue
        rel, line, rule = m.group(1), int(m.group(2)), m.group(3)
        defs = [(d[2], d[3]) for d in (view.idx.get("defs", {}).get(rel, []) if view else [])]
        other = re.match(r"(\S+?)\.py:(\d+) (\S+)", second)
        if view and other and not hand_over:
            named = [d[0] for d in view.idx.get("defs", {}).get(other.group(1) + ".py", [])
                     if d[2] <= int(other.group(2)) <= d[3]]
            variable = re.findall(r"<(?:\w+:)?(\w+)>", rule)
            if named and len(variable) == 1:
                hand_over = (f"from {other.group(1).replace('/', '.')} import {named[-1]}\n"
                             f"    return {named[-1]}({variable[0]})")
        for refusal in _refusals(root, rel, line, defs):
            entry = f"- {rule} ({rel}) turns an address away here: {refusal}"
            if entry not in lines:
                lines.append(entry)
        if len(lines) >= 6:
            break
    if not lines:
        return ""
    return ("Settle these one by one. Flask does not go on to the second rule after the first one turned an "
            "address away. For each line, would the second handler have served that address? Where it would, that "
            "line is the defect: have the first handler return what the second handler's function returns.\n"
            + "\n".join(lines)
            + (f"\nHanding an address over looks like this, in place of the abort:\n    {hand_over}" if hand_over else ""))


def _who_uses(root: Path, view, rel: str, name: str) -> str:
    """Every line of the interface that names ``name``, apart from its own
    definition, or that there is none."""
    import re
    word = re.compile(rf"\b{re.escape(name)}\b")
    used = []
    for other in view.files:
        if not other.startswith("frontend/src/") or not other.endswith((".js", ".jsx", ".ts", ".tsx")):
            continue
        try:
            text = (root / other).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if name in text:
            used += [f"{other}:{n}: {line.strip()[:120]}" for n, line in enumerate(text.splitlines(), 1)
                     if word.search(line) and not (other == rel and re.search(
                         rf"(?:const|function|async)\s+{re.escape(name)}\b|^\s*{re.escape(name)}\s*\(.*\{{\s*$", line))]
    if not used:
        return (f"Checked for you: no other line of the interface names {name}, so nobody can reach this call. "
                f"The remedy is to remove {name} whole, with the comment above it. No route is needed.")
    return f"{name} is named in {len(used)} other place(s):\n" + "\n".join(used[:8])


def places(finding: dict) -> list[tuple[str, int]]:
    """The file:line places the finding's evidence names, in its order."""
    import re
    found: list[tuple[str, int]] = []
    for m in re.finditer(r"([\w./-]+\.(?:py|jsx?|tsx?)):(\d+)", json.dumps(finding.get("evidence") or {})):
        place = (m.group(1), int(m.group(2)))
        if place not in found:
            found.append(place)
    return found


def brief(finding: dict, root: str | Path) -> str:
    """What the map knows about ``finding``: how to judge its kind, the code at
    each place it names, why that code is there, who uses it, and the tests."""
    from . import query, store
    root = Path(root).resolve()
    parts = []
    if finding.get("kind") in _GUIDANCE:
        parts.append("How to judge this: " + _GUIDANCE[finding["kind"]])
    view = None
    try:
        snapshot, _age = store.read_snapshot(root)
        index = store.load_index(root, snapshot) if snapshot else None
        if index is None:
            snapshot = store.build(root)
            index = store.load_index(root, snapshot)
        if index is not None:
            view = query.view_for(root, snapshot, index)
    except Exception:  # noqa: BLE001 - the code excerpts alone are still worth having
        view = None
    if finding.get("kind") == "url-prefix-collision":
        questions = _overlap_questions(finding, root, view)
        if questions:
            parts.append(questions)
    named = places(finding)
    routes = (view.snap.get("reachability") or {}).get("routes", []) if view else []
    for rel, line in named[:4]:
        text = _excerpt(root, rel, line, [(d[2], d[3]) for d in (view.idx.get("defs", {}).get(rel, []) if view else [])])
        if not text:
            continue
        why = _why_it_is_there(root, rel, line)
        users = next((r.get("clients") for r in routes if r["file"] == rel and abs(r["line"] - line) <= 3), None)
        if users:
            text += "\nCalled by: " + "; ".join(f"{k}: {', '.join(v[:3])}" for k, v in users.items())
        if why:
            text += f"\nWhy it is there: {why}"
        parts.append(text)
    if finding.get("kind") == "ghost-api-caller" and view:
        for rel, line in named[:2]:
            inside = [d for d in view.idx.get("defs", {}).get(rel, []) if d[2] <= line <= d[3]]
            if inside:
                name = max(inside, key=lambda d: d[2])[0]
                parts.append(_who_uses(root, view, rel, name.rsplit(".", 1)[-1]))
    if view:
        tests = query.covering_tests(view, finding.get("paths") or [])
        if tests:
            parts.append("Tests that cover these files: " + ", ".join(tests[:8]))
    text = "\n\n".join(parts)
    return text if len(text) <= BRIEF_CHARS else text[:BRIEF_CHARS].rsplit("\n", 1)[0] + "\n…"
