#!/usr/bin/env python3
"""Refuse controls and results that only pretend to work.

A button that does nothing, a progress bar driven by a timer, a route that says
"success" without doing anything: each one looks finished to whoever uses the app
and to whoever reviews the change. This check reads the lines a commit adds and
refuses the clear cases.

It is built to be right when it speaks, so it stays quiet on anything arguable.
Passing it does not prove a control works.

Usage:
    scripts/check_fakes.py --staged        lines about to be committed (pre-commit hook)
    scripts/check_fakes.py --range REVS    lines each commit in REVS adds
    scripts/check_fakes.py                 every tracked file (a report on what is already there)

What it refuses:
    empty-handler      onClick/onChange/onSubmit that is empty or only logs
    not-built          a handler that answers "coming soon" or "not implemented"
    fake-progress      progress advanced by a timer or a random number
    random-result      a score, confidence or similar taken from a random number
    empty-success      a route or tool that reports success and does nothing else
    failure-as-success an except/catch block that reports success
    made-up-result     mock, fake or dummy data outside tests
    says-so-itself     a comment admitting the code returns a placeholder or simulated answer

When a finding is honest code, say why on the same line or the line above:
    // not-a-fake: the row handles the click, this only stops the checkbox warning

Exit codes: 0 nothing found, 3 findings, 2 the check itself could not run. Findings are
not 1, which is what Python exits with when it breaks: the hook refuses only on 3.
"""
from __future__ import annotations

import argparse
import ast
import functools
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, FrozenSet, Iterator, List, NamedTuple, Optional, Set, Tuple

EXEMPT = re.compile(
    r"(^|/)(tests?|__tests__|__mocks__|fixtures|mocks|testdata|androidTest|docs|examples|migrations|node_modules|vendor|vendored|_archive)/"
    r"|(^|/)(test_[^/]*|conftest)\.py$|_test\.py$|\.(test|spec|stories)\.[jt]sx?$|Test\.kt$|\.min\.js$"
    r"|^scripts/(?:check_fakes|validate_[^/]*)\.py$"
)
ESCAPE = re.compile(r"not-a-fake:\s*(\S.{9,})")
WHY = {
    "empty-handler": "the control looks live and does nothing",
    "not-built": "the control is live but what it offers is not built",
    "fake-progress": "the progress shown is made up, not measured",
    "random-result": "a random number is presented as a result",
    "empty-success": "reports success without doing any work",
    "failure-as-success": "a failure is reported as success",
    "made-up-result": "made-up data outside the tests",
    "says-so-itself": "its own comment says the answer is a placeholder",
}


class Finding(NamedTuple):
    first: int
    last: int
    rule: str


SAYS_SO = re.compile(
    r"(?:#|//|/?\*)[^\n]*?\b(?:for now,?\s+(?:we\s+|just\s+|simply\s+)*(?:return|simulate|show|use)\b[^.\n]{0,40}?\b(?:placeholder|success|mock|dummy|fake|made-up)\b"
    r"|placeholder (?:implementation|response|results?)\b"
    r"|simulated? (?:for now|results?|responses?|progress|success)\b)", re.I)


def scan_comments(text: str) -> Iterator[Finding]:
    for m in SAYS_SO.finditer(text):
        line = text.count("\n", 0, m.start()) + 1
        yield Finding(line, line, "says-so-itself")


# ── JavaScript, TypeScript, Kotlin ────────────────────────────────────────────

NOT_BUILT = r"(?:coming soon|not (?:yet )?implemented|not implemented yet|isn't implemented|under construction)"
RESULT_WORD = r"(?:progress|percent(?:age)?|score|confidence|accuracy|similarity|relevance|eta)"
JS_HANDLER = re.compile(r"\bon(?:Click|Change|Submit)=\{")
# Any run of console calls. One call's arguments stop at the next "console.", and
# the space after it is matched in one place, so there is one way to read a run.
CONSOLE_CALLS = r"(?:console\.\w+\((?:(?!console\.)[^;{}])*\)\s*(?:;\s*)?)*"
JS_EMPTY = re.compile(
    r"^(?:async\s*)?(?:\([^()]*\)|\w+)\s*=>\s*(?:\{\s*" + CONSOLE_CALLS + r"\}|console\.\w+\(.*\)|undefined|null|void 0)$"
    r"|^(?:async\s+)?function\s*\w*\s*\([^()]*\)\s*\{\s*" + CONSOLE_CALLS + r"\}$", re.S)
JS_NOT_BUILT = re.compile(
    r"\b(?:alert|toast(?:\.\w+)?|enqueueSnackbar|show\w*|set(?:Error|Message|Snackbar|Notice|Status)\w*|notify\w*)"
    r"\(\s*[^;]{0,60}?['\"`][^'\"`\n]*" + NOT_BUILT, re.I)
JS_SAYS_KEY = re.compile(
    r"\b(?:alert|toast(?:\.\w+)?|enqueueSnackbar|show\w*|set(?:Error|Message|Snackbar|Notice|Status)\w*|notify\w*)"
    r"\(\s*[^;]{0,60}?\bt\(\s*['\"]([\w.]+)['\"]", re.I)
JS_RANDOM = re.compile(
    r"(?:\bset\w*(?:Progress|Percent|Score|Confidence|Accuracy)\w*\([^;\n]*|\b\w*" + RESULT_WORD
    + r"\w*\s*[:=](?!=)\s*[^;,\n]*)Math\.random\(", re.I)
JS_TIMER = re.compile(r"\bsetInterval\(")
JS_TICK = re.compile(
    r"\bset\w*(?:Progress|Percent)\w*\(\s*\(?(\w+)\)?\s*=>\s*(?:[^;]*?)\b\1\s*\+\s*(?:\d|Math\.random)", re.I)
JS_CATCH = re.compile(r"\bcatch\s*(?:\([^)]*\))?\s*\{")
JS_CATCH_BODY = re.compile(r"\s*" + CONSOLE_CALLS + r"return\s*\{\s*(?:success|ok)\s*:\s*true\b", re.S)
JS_MADE_UP = re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+(?:mock|fake|dummy)(?!\w*(?:Event|Ref|Node|Element)\b)[A-Z_]\w*\s*(?::[^=]+)?=\s*[\[{]\s*(?:[^\]}\s]|$)", re.M)
KT_HANDLER = re.compile(r"\bon(?:Click|CheckedChange|ValueChange)\s*=\s*\{\s*(?:\w+\s*->\s*)?\}|\.clickable\s*\{\s*\}")
KT_NOT_BUILT = re.compile(r"\b(?:Toast\.makeText|showSnackbar)\([^;\n]*\"[^\"\n]*" + NOT_BUILT, re.I)
KT_RANDOM = re.compile(r"\b\w*" + RESULT_WORD + r"\w*\s*=\s*[^\n]*\bRandom\.next", re.I)


@functools.lru_cache(maxsize=1)
def not_built_keys() -> FrozenSet[str]:
    """Translation keys whose English text says the feature is not built."""
    found: Set[str] = set()

    def walk(node, path: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                walk(value, f"{path}.{key}" if path else key)
        elif isinstance(node, str) and re.search(NOT_BUILT, node, re.I):
            found.add(path)

    for file in (Path(__file__).resolve().parents[1] / "frontend/src/locales/en").glob("*.json"):
        try:
            walk(json.loads(file.read_text(encoding="utf-8")), "")
        except (OSError, ValueError):
            continue
    return frozenset(found)


def blank_comments(text: str) -> str:
    """The text with comments blanked, every line and column where it was.

    Strings are copied through, so "https://" is not read as a comment."""
    out: List[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in "'\"`":
            j = i + 1
            while j < n and text[j] != c:
                if text[j] == "\n" and c != "`":
                    break  # an apostrophe in JSX text, not a string
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        elif text.startswith("//", i) and (i == 0 or text[i - 1] != ":"):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(re.sub(r"[^\n]", " ", text[i:j]))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def closing(text: str, start: int) -> int:
    """Index of the bracket closing the one at ``start``, or -1."""
    pairs = {"{": "}", "(": ")"}
    opened, closed = text[start], pairs[text[start]]
    depth = 0
    for i in range(start, min(len(text), start + 20000)):
        if text[i] == opened:
            depth += 1
        elif text[i] == closed:
            depth -= 1
            if depth == 0:
                return i
    return -1


def own_tag(text: str, at: int) -> str:
    """The attributes of the JSX element an attribute at ``at`` belongs to."""
    i, depth = at - 1, 0
    while i >= 0 and at - i < 4000:
        c = text[i]
        if c == "}":
            depth += 1
        elif c == "{":
            depth -= 1
        elif c == "<" and depth == 0 and i + 1 < len(text) and text[i + 1].isalpha():
            break
        i -= 1
    end, depth = at, 0
    while end < len(text) and end - at < 4000:
        c = text[end]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        elif c == ">" and depth == 0:
            break
        end += 1
    return text[max(i, 0):end]


def scan_js(raw: str) -> Iterator[Finding]:
    text = blank_comments(raw)

    def span(a: int, b: int, rule: str) -> Finding:
        return Finding(text.count("\n", 0, a) + 1, text.count("\n", 0, b) + 1, rule)

    for m in JS_HANDLER.finditer(text):
        end = closing(text, m.end() - 1)
        if end < 0 or not JS_EMPTY.match(text[m.end():end].strip()):
            continue
        # A control that is switched off, or that only displays a value, promises nothing.
        if re.search(r"\b(?:disabled|readOnly|inert)\b(?!=\{false\})", own_tag(text, m.start())):
            continue
        yield span(m.start(), end, "empty-handler")
    for m in JS_NOT_BUILT.finditer(text):
        yield span(m.start(), m.end(), "not-built")
    for m in JS_SAYS_KEY.finditer(text):
        if m.group(1) in not_built_keys():
            yield span(m.start(), m.end(), "not-built")
    for m in JS_RANDOM.finditer(text):
        yield span(m.start(), m.end(), "fake-progress" if re.search("progress|percent|eta", m.group(0), re.I) else "random-result")
    for m in JS_TIMER.finditer(text):
        end = closing(text, m.end() - 1)
        tick = JS_TICK.search(text, m.end(), end) if end > 0 else None
        if tick:
            yield span(tick.start(), tick.end(), "fake-progress")
    for m in JS_CATCH.finditer(text):
        body = JS_CATCH_BODY.match(text, m.end())
        if body:
            yield span(m.start(), body.end(), "failure-as-success")
    for m in JS_MADE_UP.finditer(text):
        yield span(m.start() + len(m.group(0)) - len(m.group(0).lstrip()), m.end(), "made-up-result")


def scan_kotlin(raw: str) -> Iterator[Finding]:
    text = blank_comments(raw)
    for rx, rule in ((KT_HANDLER, "empty-handler"), (KT_NOT_BUILT, "not-built"), (KT_RANDOM, "random-result")):
        for m in rx.finditer(text):
            if rule == "empty-handler" and re.search(r"enabled\s*=\s*false", text[max(0, m.start() - 200):m.end() + 200]):
                continue
            yield Finding(text.count("\n", 0, m.start()) + 1, text.count("\n", 0, m.end()) + 1, rule)


# ── Python ────────────────────────────────────────────────────────────────────

RANDOM_CALLS = {"random", "uniform", "randint", "gauss", "triangular", "normalvariate"}
PY_RESULT = re.compile(r"(?:^|_)(?:" + RESULT_WORD + r"|success)$", re.I)
PY_MADE_UP = re.compile(r"^(?:mock|fake|dummy)_\w+$", re.I)
CHANGING = {"POST", "PUT", "PATCH", "DELETE"}
# Calls that only shape an answer or write a log line; anything else counts as work.
SHAPING = {"jsonify", "success_response", "make_response", "ToolResult", "TaskResult", "dict", "str", "int", "len", "list",
           "isoformat", "now", "utcnow", "format", "info", "debug", "warning", "error", "exception", "print"}


def call_name(node: ast.AST) -> str:
    f = node.func if isinstance(node, ast.Call) else node
    return f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")


def is_random(node: ast.AST) -> bool:
    for n in ast.walk(node):
        if isinstance(n, ast.Call) and call_name(n) in RANDOM_CALLS:
            f = n.func
            if isinstance(f, ast.Attribute) and call_name(f.value) in ("random", "Random", "np"):
                return True
    return False


def says_success(node: Optional[ast.AST]) -> bool:
    """A returned value that states success in so many words."""
    if node is None:
        return False
    for n in ast.walk(node):
        if isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values):
                if isinstance(k, ast.Constant) and k.value in ("success", "ok") and isinstance(v, ast.Constant) and v.value is True:
                    return True
                if isinstance(k, ast.Constant) and k.value == "status" and isinstance(v, ast.Constant) and v.value in ("success", "completed", "started", "queued"):
                    return True
        if isinstance(n, ast.Call):
            if call_name(n) == "success_response":
                return True
            if any(k.arg == "success" and isinstance(k.value, ast.Constant) and k.value.value is True for k in n.keywords):
                return True
    return False


def is_literal(node: ast.AST) -> bool:
    """A non-empty list or dict written out in the code."""
    try:
        return bool(ast.literal_eval(node))
    except (ValueError, TypeError, SyntaxError):
        return False


def admits_failure(node: ast.AST) -> bool:
    """An answer that carries the error, or says the thing asked about is not available."""
    for n in ast.walk(node):
        if isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values):
                key = str(getattr(k, "value", ""))
                if re.search(r"error|warning|message|reason|detail", key, re.I):
                    return True
                if re.search(r"available|healthy|reachable|running", key, re.I) and isinstance(v, ast.Constant) and not v.value:
                    return True
        if isinstance(n, ast.keyword) and n.arg and re.search(r"error|warning|message|reason|output", n.arg, re.I):
            return True
    return False


def route_changes_something(fn: ast.AST) -> bool:
    for d in fn.decorator_list:
        if not isinstance(d, ast.Call):
            continue
        name = call_name(d)
        if name in ("post", "put", "patch", "delete"):
            return True
        if name == "route":
            for k in d.keywords:
                if k.arg == "methods" and isinstance(k.value, (ast.List, ast.Tuple)):
                    if any(isinstance(e, ast.Constant) and e.value in CHANGING for e in k.value.elts):
                        return True
    return False


def scan_python(text: str) -> Iterator[Finding]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return
    tool_methods: Set[ast.AST] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and any(re.search(r"Tool$|Handler$", call_name(b)) for b in node.bases):
            tool_methods.update(f for f in node.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and f.name in ("execute", "_execute", "run"))
    for node in ast.walk(tree):
        line, last = getattr(node, "lineno", 0), getattr(node, "end_lineno", 0)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node in tool_methods or route_changes_something(node):
                body = node.body[1:] if ast.get_docstring(node) else node.body
                calls = [call_name(n) for s in body for n in ast.walk(s) if isinstance(n, ast.Call)]
                simple = all(isinstance(s, (ast.Return, ast.Expr, ast.Pass)) for s in body)
                if simple and body and isinstance(body[-1], ast.Return) and says_success(body[-1].value) and set(calls) <= SHAPING:
                    yield Finding(line, last, "empty-success")
        elif isinstance(node, ast.ExceptHandler):
            tail = node.body[-1]
            only_logs = all(isinstance(s, (ast.Expr, ast.Pass)) for s in node.body[:-1])
            # Naming one narrow exception is usually a real answer ("already gone"); a catch-all is not.
            broad = node.type is None or call_name(node.type) in ("Exception", "BaseException")
            if broad and only_logs and isinstance(tail, ast.Return) and says_success(tail.value) and not admits_failure(tail.value):
                calls = {call_name(n) for s in node.body for n in ast.walk(s) if isinstance(n, ast.Call)}
                if calls <= SHAPING:
                    yield Finding(line, last, "failure-as-success")
        elif isinstance(node, ast.For):
            calls = [call_name(n) for s in node.body for n in ast.walk(s) if isinstance(n, ast.Call)]
            shows = [c for c in calls if re.search(r"progress|emit", c, re.I)]
            if "sleep" in calls and shows and not [c for c in calls if c not in shows and c not in SHAPING and c != "sleep"]:
                yield Finding(line, last, "fake-progress")
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [call_name(t) for t in targets]
            if any(PY_RESULT.search(n) for n in names) and is_random(node.value):
                yield Finding(line, last, "random-result")
            if any(PY_MADE_UP.match(n) for n in names) and isinstance(node.value, (ast.Dict, ast.List)) and is_literal(node.value):
                yield Finding(line, last, "made-up-result")
        elif isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and isinstance(k.value, str) and PY_RESULT.search(k.value) and is_random(v):
                    yield Finding(k.lineno, v.end_lineno or k.lineno, "random-result")
        elif isinstance(node, ast.keyword) and node.arg and PY_RESULT.search(node.arg) and is_random(node.value):
            yield Finding(node.value.lineno, node.value.end_lineno or node.value.lineno, "random-result")


# ── Files and lines ───────────────────────────────────────────────────────────

SCANNERS = {".py": scan_python, ".js": scan_js, ".jsx": scan_js, ".ts": scan_js, ".tsx": scan_js, ".kt": scan_kotlin}


def scanner_for(path: str):
    if EXEMPT.search(path):
        return None
    dot = path.rfind(".")
    return SCANNERS.get(path[dot:]) if dot > 0 else None


def scan(path: str, text: str, added: Optional[Set[int]] = None) -> List[Tuple[int, str, str]]:
    """Findings as (line, rule, source line). With ``added``, only those a new line takes part in."""
    scanner = scanner_for(path)
    if scanner is None:
        return []
    lines = text.splitlines()
    out = []
    for f in sorted({*scanner(text), *scan_comments(text)}):
        span = range(f.first, f.last + 1)
        if added is not None and not added.intersection(span):
            continue
        if any(ESCAPE.search(lines[n - 1]) for n in range(max(1, f.first - 1), min(f.last, len(lines)) + 1)):
            continue
        out.append((f.first, f.rule, lines[f.first - 1].strip()[:120]))
    return out


def git(*args: str) -> str:
    done = subprocess.run(["git", *args], capture_output=True, check=True)
    return done.stdout.decode("utf-8", "replace")


def added_lines(patch: str) -> Dict[str, Set[int]]:
    """New-side line numbers each file of a --unified=0 patch adds."""
    out: Dict[str, Set[int]] = {}
    path, left = None, 0
    for line in patch.split("\n"):
        if left:
            if line[:1] == "+":
                left -= 1
            continue
        if line.startswith("diff --"):
            path = None
        elif line.startswith("+++ "):
            name = line[4:].rstrip("\t")
            path = name[2:] if name.startswith("b/") else None
        elif line.startswith("@@") and path:
            m = re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", line)
            if m:
                start, left = int(m.group(1)), int(m.group(2) or 1)
                out.setdefault(path, set()).update(range(start, start + left))
    return out


DIFF = ("--unified=0", "--no-color", "--no-ext-diff", "--no-renames", "--src-prefix=a/", "--dst-prefix=b/", "--diff-filter=AM")


def report(path: str, found: List[Tuple[int, str, str]], label: str = "") -> int:
    for line, rule, source in found:
        print(f"✗ {label}{path}:{line} [{rule}] {WHY[rule]}")
        print(f"    {source}")
    return len(found)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Refuse controls and results that only pretend to work.")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--staged", action="store_true")
    mode.add_argument("--range", metavar="REVS")
    args = ap.parse_args(argv)
    count = 0
    if args.staged:
        for path, added in added_lines(git("diff", "--cached", *DIFF)).items():
            if scanner_for(path):
                count += report(path, scan(path, git("show", f":{path}"), added))
    elif args.range:
        for commit in git("rev-list", "--no-merges", *args.range.split()).split():
            for path, added in added_lines(git("show", "--format=", *DIFF, commit)).items():
                if scanner_for(path):
                    count += report(path, scan(path, git("show", f"{commit}:{path}"), added), f"{commit[:9]} ")
    else:
        root = git("rev-parse", "--show-toplevel").strip()
        for path in git("-C", root, "ls-files", "-z").split("\0"):
            if path and scanner_for(path):
                try:
                    with open(f"{root}/{path}", encoding="utf-8", errors="replace") as fh:
                        count += report(path, scan(path, fh.read()))
                except (FileNotFoundError, IsADirectoryError):
                    continue
    if not count:
        print("✓ No controls or results that only pretend to work." if not args.staged else "✓ Staged changes add nothing that only pretends to work.")
        return 0
    if args.staged:
        print("\nRefusing the commit: make it work, or take it out until it does.")
        print("If a line above is honest, say why on it or on the line before:")
        print("    not-a-fake: <the reason, in a few words>")
    else:
        print(f"\n{count} found.")
    return 3


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # a fault here must never stop someone's commit
        print(f"check_fakes.py could not run: {exc}", file=sys.stderr)
        sys.exit(2)
