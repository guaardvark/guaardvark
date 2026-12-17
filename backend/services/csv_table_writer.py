"""A table of any length from a model that writes a few rows at a time.

One reply holds only so many rows: the call is cut off after a few minutes,
and a long table asked for at once came back short or not at all. The table is
asked for in parts, the way backend/utils/bulk_csv_generator.py makes one page
per call. Each part is sized by how long the rows turn out to be, a part that
fails is asked for again and smaller, and the rows are counted until the number
asked for is there. Rows go to the file as they arrive, so a run that stops
early keeps what it has.
"""

from __future__ import annotations

import csv
import io
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

logger = logging.getLogger(__name__)

# The first part, which shows how long the rows are.
FIRST_PART = 10
# Characters a part aims for: about 30 s of writing for a 12B model on a 16 GB card.
PART_CHARS = 6000
MAX_PART = 50
# Parts in a row that brought nothing new before the table is given up.
MAX_FAILED_PARTS = 4
# Rows this short repeat by chance (yes/no, a color), so a repeat is kept.
REPEAT_MIN_CHARS = 20
# Earlier rows shown to the model so it writes different ones.
SHOWN_ROWS = 40
SHOWN_CHARS = 110


@dataclass
class Table:
    """What was written. ``rows`` holds data rows; ``columns`` the header, if one was asked for."""

    columns: Optional[List[str]] = None
    rows: List[List[str]] = field(default_factory=list)
    width: int = 0
    size_bytes: int = 0
    stopped: bool = False
    problem: Optional[str] = None      # why it has fewer rows than asked for
    preview: str = ""


def _text(rows: List[List[str]]) -> str:
    # Written from parsed rows, so quoting is the csv module's.
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator="\n").writerows(rows)
    return buffer.getvalue()


def _key(row: List[str]) -> str:
    return " ".join(" ".join(row).lower().split())


def _prompt(description: str, filename: str, total: int, want: int, headers: bool, table: Table) -> str:
    done = len(table.rows)
    whole = want >= total
    lines = ["Generate a CSV file based on these specifications." if whole
             else "Generate one part of a CSV file based on these specifications.",
             "Output ONLY valid CSV data, no explanations.", "",
             f"Filename: {filename}", f"Description: {description}"]
    if whole:
        lines += [f"Include Headers: {headers}", f"Number of Rows: {total}"]
    else:
        lines += [f"The whole table will have {total} rows and is written in parts. Whatever number of rows the "
                  f"description names, write exactly {want} rows now: rows {done + 1} to {done + want}."]
        if not done:
            lines += ["Start with a header row that names the columns." if headers else "Write no header row."]
    if done:
        if table.columns:
            lines += ["", "Write no header row. The columns, in this order, are:", _text([table.columns]).strip()]
        else:
            lines += ["", f"Write no header row. Every row has {table.width} column(s), like this one:",
                      _text([table.rows[0]]).strip()]
        shown = [_key(row)[:SHOWN_CHARS] for row in table.rows[-SHOWN_ROWS:]]
        lines += ["", "These rows are already in the table. Write new ones that differ from them:",
                  *(f"- {row}" for row in shown)]
    lines += ["", "Requirements:", "- Use proper CSV formatting with quoted strings where needed",
              "- Ensure consistent column count across all rows", "- Generate realistic, varied data", "",
              "Generate the CSV content now:"]
    return "\n".join(lines)


def _new_rows(rows: List[List[str]], width: int, table: Table, seen: set,
              last_part: List[List[str]]) -> Tuple[List[List[str]], Optional[str]]:
    """The rows of a later part to add, or why there are none."""
    if table.columns and rows and _key(rows[0]) == _key(table.columns):
        rows = rows[1:]
    if rows and width != table.width:
        return [], f"a part has {width} column(s) where the table has {table.width}"
    if rows and rows == last_part:
        return [], "the model repeats the same rows"
    fresh = []
    for row in rows:
        key = _key(row)
        if len(key) >= REPEAT_MIN_CHARS and key in seen:
            continue
        seen.add(key)
        fresh.append(row)
    return fresh, None if fresh else "the model has no new rows to add"


def write_table(ask: Callable[[str], str], parse: Callable[[str], Tuple[List[List[str]], int, Optional[str]]],
                path: str, *, description: str, filename: str, row_count: int, headers: bool = True,
                progress: Optional[Callable[[int, int], None]] = None,
                stopped: Optional[Callable[[], bool]] = None,
                sleep: Callable[[float], None] = time.sleep) -> Table:
    """Write ``row_count`` rows to ``path``.

    ``ask`` sends a prompt and returns the reply; ``parse`` finds the table in
    it. Nothing is written until a part is usable. An error from ``ask`` is
    retried like an unusable reply and ends in ``Table.problem``.
    """
    table = Table()
    seen: set = set()
    last_part: List[List[str]] = []
    part = FIRST_PART
    failed = 0
    while len(table.rows) < row_count:
        if stopped and stopped():
            table.stopped = True
            break
        want = min(part, row_count - len(table.rows))
        problem = None
        rows: List[List[str]] = []
        width = 0
        try:
            reply = ask(_prompt(description, filename, row_count, want, headers, table))
        except Exception as e:  # noqa: BLE001 - a slow or dropped call is tried again, smaller
            problem = f"the model call failed: {e}"
            logger.warning("CSV %s: %d rows asked, %s", filename, want, problem)
            if failed + 1 < MAX_FAILED_PARTS:
                sleep(1 + failed)
        else:
            if not reply:
                problem = "the model returned an empty reply"
            else:
                rows, width, problem = parse(reply)
                if not problem and not table.rows and headers and len(rows) < 2:
                    problem = "it holds a single row, where a header and at least one data row are needed"
                if problem:
                    problem = f"the model's reply is not a usable CSV table: {problem}. Its reply began: {reply[:200]!r}"
        if not problem and not table.rows:
            table.width = width
            if headers:
                table.columns, rows = rows[0], rows[1:]
            fresh = rows
            seen.update(_key(row) for row in fresh)
        elif not problem:
            fresh, problem = _new_rows(rows, width, table, seen, last_part)
        if problem:
            table.problem = problem
            failed += 1
            part = max(1, want // 2)
            if failed >= MAX_FAILED_PARTS:
                break
            continue

        failed, table.problem, last_part = 0, None, rows
        fresh = fresh[:row_count - len(table.rows)]
        first = not table.rows
        text = _text(([table.columns] if first and table.columns else []) + fresh)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w" if first else "a", encoding="utf-8", newline="") as f:
            f.write(text)
        table.rows += fresh
        table.size_bytes += len(text.encode("utf-8"))
        if len(table.preview) <= 500:
            table.preview += text
        part = max(1, min(MAX_PART, int(PART_CHARS * len(fresh) / max(1, len(text)))))
        if progress:
            progress(len(table.rows), row_count)
    return table
