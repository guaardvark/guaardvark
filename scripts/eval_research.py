#!/usr/bin/env python3
"""Measure how well the chat researches: reads past one screen, searches, keeps going.

Each item in backend/tests/fixtures/research/items.json is a conversation of one
or more turns, sent through the real chat path (POST /api/chat/unified, plan
mode off) in a fresh session. Each turn's reply is scored by code:

  facts      share of the turn's gold facts the reply states (each fact is a
             list of patterns; any one matching counts)
  false      patterns for claims the code contradicts; any match fails the turn
  grounded   every file path the reply names exists (scripts/eval_self_analysis.py)
  citations  every path:line it gives is inside that file

A turn passes at facts >= PASS_FACTS with no false claim, grounded and cited
correctly. The log also records every tool call with its arguments, so how far
the agent read is visible next to the score.

Approval cards for read-only tools (APPROVE_TOOLS) are approved once, the way
a person answering the card would; any other card is declined. Every session
is deleted. A JSON log goes to logs/research_evals/.

    backend/venv/bin/python scripts/eval_research.py
    backend/venv/bin/python scripts/eval_research.py --fixture path/to/more_items.json --only plan-code
    backend/venv/bin/python scripts/eval_research.py --model gemma4:e2b --tag small
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FIXTURE = ROOT / "backend" / "tests" / "fixtures" / "research" / "items.json"
OUT_DIR = ROOT / "logs" / "research_evals"
API = "http://127.0.0.1:5000"
TURN_TIMEOUT_S = 900
PASS_FACTS = 0.6
# system_command runs only read commands (ls, cat, grep, head, tail, wc, find).
APPROVE_TOOLS = {"system_command"}


def score_facts(reply: str, facts: list, false: list) -> dict:
    text = reply or ""
    hit = [any(re.search(p, text, re.I | re.S) for p in alts) for alts in facts]
    wrong = [p for p in false if re.search(p, text, re.I | re.S)]
    return {
        "facts": round(sum(hit) / len(hit), 2) if hit else 1.0,
        "missed": [alts[0] for alts, ok in zip(facts, hit) if not ok],
        "false_claims": wrong,
    }


def reading_trace(calls: list) -> list:
    """One line per call that read or searched something, with where it read."""
    out = []
    for name, params in calls:
        p = params or {}
        if name == "read_code":
            path = p.get("filepath") or p.get("file_path") or p.get("path")
            out.append(f"read_code {path} {p.get('start_line') or 1}-{p.get('end_line') or ''}")
        elif name == "read_result":
            out.append(f"read_result {p.get('id')} {p.get('start_line') or ''}{' /' + str(p.get('pattern')) + '/' if p.get('pattern') else ''}")
        elif name == "system_command":
            out.append(f"system_command {str(p.get('command'))[:80]}")
        elif name in ("read_document_section", "get_document_outline"):
            out.append(f"{name} {p.get('source_filename') or p.get('document_id')} "
                       f"{p.get('heading_path') or p.get('page_label') or ''} offset={p.get('offset', 0)}")
        else:
            args = ", ".join(f"{k}={str(v)[:40]}" for k, v in p.items())
            out.append(f"{name}({args})")
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fixture", action="append", help="items file (repeatable); default the tracked set")
    parser.add_argument("--model")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--tag", default="")
    args = parser.parse_args(argv)

    import requests
    import socketio
    from scripts.eval_plan_mode import active_model, gpu_is_busy, switch_model
    from scripts.eval_self_analysis import score as score_paths

    busy = gpu_is_busy()
    if busy:
        print(f"The GPU is in use by {busy}; not measuring.", file=sys.stderr)
        return 2
    items = []
    for f in args.fixture or [str(FIXTURE)]:
        items += json.loads(Path(f).read_text())["items"]
    items = [i for i in items if not args.only or i["id"] in args.only]
    original = active_model()
    model = args.model or original
    if not switch_model(model):
        print(f"Could not switch the chat model to {model}.", file=sys.stderr)
        return 2

    events: dict = {}
    sio = socketio.Client(reconnection=True)

    @sio.on("*")
    def _any(event, data):
        if isinstance(data, dict) and data.get("session_id"):
            events.setdefault(data["session_id"], []).append((event, data))

    @sio.on("chat:tool_approval_request")
    def _answer(data):
        tools = set(data.get("tools") or [])
        ok = bool(tools) and tools <= APPROVE_TOOLS and not data.get("consent")
        sio.emit("chat:tool_approval_response", {"session_id": data.get("session_id"), "approved": ok,
                                                  "scope": "once", "approval_id": data.get("approval_id"),
                                                  "request_id": data.get("request_id")})

    sio.connect(API, headers={"Cookie": "research_eval=1"}, transports=["websocket"], wait_timeout=10)
    results = []
    try:
        for rep in range(1, args.repeat + 1):
            for item in items:
                sid = f"rs-eval-{uuid.uuid4().hex[:10]}"
                sio.emit("chat:join", {"session_id": sid})
                time.sleep(0.3)
                for t, turn in enumerate(item["turns"], 1):
                    seen = len(events.get(sid, []))
                    t0 = time.time()
                    requests.post(f"{API}/api/chat/unified", timeout=60,
                                  json={"session_id": sid, "message": turn["message"], "options": {}})
                    data, end = None, time.time() + TURN_TIMEOUT_S
                    while time.time() < end and data is None:
                        for ev, d in events.get(sid, [])[seen:]:
                            if ev in ("chat:complete", "chat:error"):
                                data = d
                                break
                        time.sleep(0.5)
                    turn_events = events.get(sid, [])[seen:]
                    reply = (data or {}).get("response") or (data or {}).get("error") or ""
                    calls = [(d.get("tool"), d.get("params")) for ev, d in turn_events if ev == "chat:tool_call"]
                    facts = score_facts(reply, turn.get("facts", []), turn.get("false", []))
                    paths = score_paths(reply, item.get("gold_files", []))
                    ok = (facts["facts"] >= PASS_FACTS and not facts["false_claims"]
                          and paths["checks"]["grounded"] and paths["checks"]["citations"])
                    row = {"id": item["id"], "turn": t, "rep": rep, "secs": round(time.time() - t0, 1),
                           "timed_out": data is None, "pass": ok, **facts,
                           "missing_paths": paths["missing"], "bad_lines": paths["bad_lines"],
                           "tool_calls": len(calls), "reads": reading_trace(calls), "reply": reply[:3000]}
                    results.append(row)
                    flag = "PASS" if ok else "FAIL"
                    print(f"{item['id']:<22} t{t} r{rep} {row['secs']:>6.1f}s {flag} facts={facts['facts']:.2f} "
                          f"false={len(facts['false_claims'])} calls={len(calls)}", flush=True)
                    for line in row["reads"]:
                        print(f"    {line}", flush=True)
                requests.delete(f"{API}/api/enhanced-chat/sessions/{sid}", timeout=30)
    finally:
        sio.disconnect()
        if original and original != model:
            switch_model(original)

    n = len(results)
    summary = {"model": model, "turns": n, "passed": sum(r["pass"] for r in results),
               "mean_facts": round(sum(r["facts"] for r in results) / n, 3) if n else None,
               "false_claims": sum(len(r["false_claims"]) for r in results),
               "invented_paths": sum(len(r["missing_paths"]) for r in results),
               "mean_tool_calls": round(sum(r["tool_calls"] for r in results) / n, 1) if n else None,
               "median_secs": sorted(r["secs"] for r in results)[n // 2] if n else None,
               "timed_out": sum(r["timed_out"] for r in results),
               "measured": dt.date.today().isoformat(), "tag": args.tag}
    print(json.dumps(summary, indent=1))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{dt.datetime.now():%Y%m%d-%H%M%S}-{model.replace(':', '_')}{'-' + args.tag if args.tag else ''}.json"
    out.write_text(json.dumps({"summary": summary, "results": results}, indent=1))
    print(f"log: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
