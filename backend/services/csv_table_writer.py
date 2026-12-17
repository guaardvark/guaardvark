"""A table of any length from a model that writes a few rows at a time.

One reply holds only so many rows: the call is cut off after a few minutes,
and a long table asked for at once came back short or not at all. The table is
asked for in parts, the way backend/utils/bulk_csv_generator.py makes one page
per call. Each part is sized by how long the rows turn out to be, a part that
fails is asked for again and smaller, and the rows are counted until the number
asked for is there. A row that nearly copies an earlier one is left out, and
one shorter than the description's own "at least 200 words" is asked for again
with that said, as the page generator does. When the rows are long texts the
model first lists what each will be about, the page generator's topics: left to
itself it returns to the same few subjects. A long table whose first column
names things gets its names the same way. Rows go to the file as they arrive, so a run that stops
early keeps what it has.
"""

from __future__ import annotations

import csv
import io
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

logger = logging.getLogger(__name__)

# The first part, which shows how long the rows are.
FIRST_PART = 10
# Characters a part aims for: about 30 s of writing for a 12B model on a 16 GB card.
PART_CHARS = 6000
MAX_PART = 40
# A reply this many times longer than its part should be has lost its way.
RUNAWAY = 3
# Parts in a row that brought nothing new before the table is given up.
MAX_FAILED_PARTS = 4
# Rows this short repeat by chance (yes/no, a color), so a repeat is kept.
REPEAT_MIN_CHARS = 20
# Earlier rows shown to the model so it writes different ones.
SHOWN_ROWS = 20
SHOWN_CHARS = 200
# First cells of earlier rows shown, which is where a table's names usually are.
SHOWN_FIRST = 400
# Two texts of this many words or more are copies when they share this much of
# their wording.
COPY_MIN_WORDS = 25
COPY_SHARE = 0.6
# With a least length, a part is short enough for the model to give each row its
# due, and after this many tries at one row a shorter one is taken.
LENGTH_PART = 3
LENGTH_TRIES = 4
# Ideas asked for at a time, and how many earlier ones the model is shown.
IDEAS_PART = 25
SHOWN_IDEAS = 150
# A table longer than this whose first column holds names gets them from a list.
NAMED_ROWS = 50
SHOWN_NAMES = 1500
# Lists in a row without a new idea before the model is taken to have no more.
EMPTY_LISTS = 3

_LEAST_WORDS = re.compile(
    r"(?:\bat\s+least|\bminimum(?:\s+of)?|\bno\s+(?:less|fewer)\s+than|\bmin\.?)\s+(\d{2,4})[\s-]+words?\b"
    r"|\b(\d{2,4})\s*\+\s*words?\b|\b(\d{2,4})\s+words?\s+(?:or\s+more|minimum|at\s+least)\b", re.IGNORECASE)


@dataclass
class Table:
    """What was written. ``rows`` holds data rows; ``columns`` the header, if one was asked for."""

    columns: Optional[List[str]] = None
    rows: List[List[str]] = field(default_factory=list)
    width: int = 0
    size_bytes: int = 0
    stopped: bool = False
    least_words: int = 0               # the length the description asks of each row's text
    repeated: int = 0                  # rows with a name an earlier row has, where names were to differ
    under_length: int = 0              # rows taken although shorter than that
    problem: Optional[str] = None      # why it has fewer rows than asked for
    preview: str = ""


def _text(rows: List[List[str]]) -> str:
    # Written from parsed rows, so quoting is the csv module's.
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator="\n").writerows(rows)
    return buffer.getvalue()


def least_words(description: str) -> int:
    """The least length a description asks for ("at least 200 words each"), or 0."""
    m = _LEAST_WORDS.search(description or "")
    return int(next(g for g in m.groups() if g)) if m else 0


def _words(row: List[str]) -> int:
    """The length of a row's longest cell, which is where a length is meant."""
    return max((len(cell.split()) for cell in row), default=0)


def _key(row: List[str]) -> str:
    return " ".join(" ".join(row).lower().split())


def _prompt(description: str, filename: str, total: int, want: int, headers: bool, table: Table,
            came_short: int = 0, ideas: Optional[List[str]] = None, named: bool = False) -> str:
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
            lines += ["Start with a header row that names the columns." if headers else "Write no header row.",
                      "Use only the columns the description asks for. Add no ID or row number column unless it does."]
    if done:
        if table.columns:
            lines += ["", "Write no header row. The columns, in this order, are:", _text([table.columns]).strip()]
        else:
            lines += ["", f"Write no header row. Every row has {table.width} column(s), like this one:",
                      _text([table.rows[0]]).strip()]
    if done and (named or not ideas):
        # As CSV: the model writes its rows the way these look.
        shown = [_text([[cell[:SHOWN_CHARS] for cell in row]]).strip() for row in table.rows[-SHOWN_ROWS:]]
        lines += ["", "The last rows of the table so far. Go on with new ones in the same form, with different content:",
                  *shown]
        first = list(dict.fromkeys(row[0].strip() for row in table.rows[-SHOWN_FIRST:]))
        if not named and len(table.rows) > SHOWN_ROWS and table.width > 1 and max(map(len, first)) <= 60:
            lines += ["", "First column values already used. Use others, unless the description calls for repeats:",
                      "; ".join(first)]
    if ideas and named:
        lines += ["", "Write one row for each of these, in this order, with it as the first column:", *ideas]
    elif ideas:
        lines += ["", "Write one row for each of these, in this order. They say what a row is about; they are not a "
                  "column:",
                  *(f"- {idea}" for idea in ideas)]
    lines += ["", "Requirements:", "- Use proper CSV formatting with quoted strings where needed",
              "- Ensure consistent column count across all rows", "- Generate realistic, varied data"]
    if table.least_words:
        # Asked for a little more than is needed: models land just under a number.
        lines += [f"- The main text of every row has {int(table.least_words * 1.2)} words or more. Write it out in "
                  f"full detail; a row under {table.least_words} words is thrown away"]
        if came_short:
            lines += [f"- Your last try had only {came_short} words in a row, which is too short. Add more detail "
                      f"until it passes {table.least_words} words"]
    lines += ["", "Generate the CSV content now:"]
    return "\n".join(lines)


_BULLET = re.compile(r"^\s*(?:[-*\u2022]|\d+\s*[.):])\s*")


class _Ideas:
    """What the coming rows are about, asked for a list at a time."""

    def __init__(self, ask: Callable[..., str], description: str, total: int) -> None:
        self._ask, self._description, self._total = ask, description, total
        self._used: List[str] = []
        self._words: List[frozenset] = []
        self._waiting: List[str] = []
        self._off = False
        self._empty = 0

    def _more(self, want: int) -> None:
        lines = [f"A table of {self._total} rows is being written from this description:", "", self._description, "",
                 f"Do not write the table. List {want} ideas, one for each of the next rows: what that row is about, "
                 "in at most 20 words, specific enough that no two rows could be mistaken for each other. Spread them "
                 "over everything the description allows. One idea per line, nothing else."]
        if self._used:
            lines += ["", "These are taken. Do not use them again or vary them:",
                      *(f"- {idea}" for idea in self._used[-SHOWN_IDEAS:])]
        for line in self._ask("\n".join(lines), RUNAWAY * want * 150).split("\n"):
            idea = _BULLET.sub("", line).strip().strip("*\"")
            words = frozenset(w for w in re.findall(r"\w+", idea.lower()) if len(w) > 3)
            # A heading or a closing remark is not an idea.
            if len(words) < 3 or idea.endswith(":"):
                continue
            if any(len(words & other) >= COPY_SHARE * len(words | other) for other in self._words):
                continue
            self._words.append(words)
            self._used.append(idea)
            self._waiting.append(idea)

    @property
    def off(self) -> bool:
        """The model has no more to give."""
        return self._off and not self._waiting

    def next(self, count: int, remaining: int) -> List[str]:
        """Up to ``count`` ideas for the next rows; [] when the model gives none."""
        if len(self._waiting) < count and not self._off:
            before = len(self._waiting)
            try:
                self._more(max(5, min(IDEAS_PART, remaining)))
            except Exception as e:  # noqa: BLE001 - the rows can be written without them
                logger.warning("No ideas for the next CSV rows: %s", e)
            self._empty = self._empty + 1 if len(self._waiting) == before else 0
            self._off = self._empty >= EMPTY_LISTS
            if not self._waiting and not self._off:
                return self.next(count, remaining)
        return self._waiting[:count]

    def done(self, written: List[str]) -> None:
        self._waiting = [idea for idea in self._waiting if idea not in written]


class _Names(_Ideas):
    """Values for the first column of a table that names things, none used twice."""

    def __init__(self, ask: Callable[..., str], description: str, total: int, table: Table) -> None:
        super().__init__(ask, description, total)
        self._column = table.columns[0] if table.columns else "first column"
        self._used = [row[0].strip() for row in table.rows]
        self._taken = {name.lower() for name in self._used}

    def _more(self, want: int) -> None:
        want = max(want, IDEAS_PART) * 2
        lines = [f"A table of {self._total} rows is being written from this description:", "", self._description, "",
                 f"Do not write the table. List {want} new values for its \"{self._column}\" column, one per line, "
                 "nothing else. Every one names something different; a new size, color or wording of the same thing "
                 "does not count. Go into less common kinds and corners of the subject not covered yet."]
        lines += ["", "These are taken:", "; ".join(self._used[-SHOWN_NAMES:])]
        for line in self._ask("\n".join(lines), want * 45).split("\n"):
            name = _BULLET.sub("", line).strip().strip("*\",")
            if not name or name.endswith(":") or len(name) > 60 or name.lower() in self._taken:
                continue
            self._taken.add(name.lower())
            self._used.append(name)
            self._waiting.append(name)


def _names_things(table: Table) -> bool:
    """Whether the first column tells the rows apart by name: text, not numbers
    or dates, and different in every row so far."""
    first = [row[0].strip() for row in table.rows]
    return (table.width > 1 and len(first) >= 5 and len({name.lower() for name in first}) == len(first)
            and all(len(name) <= 60 and sum(c.isalpha() for c in name) > len(name) / 2 for name in first))


class _Copies:
    """Finds a text that nearly repeats an earlier one."""

    def __init__(self) -> None:
        self._seen: List[frozenset] = []

    def is_copy(self, row: List[str]) -> bool:
        words = _key(row).split()
        if len(words) < COPY_MIN_WORDS:
            return False
        mine = frozenset(words)
        if any(len(mine & other) >= COPY_SHARE * len(mine | other) for other in self._seen):
            return True
        self._seen.append(mine)
        return False


def _one_column(reply: str) -> List[List[str]]:
    """The rows of a one-column table: one a line, however each is quoted."""
    rows = []
    # Rows run together on one line are parted where one quote closes and the next opens.
    for line in re.sub(r'"\s*,\s*"(?:\s*,\s*")?(?=\S)', '"\n"', reply).split("\n"):
        text = line.strip()
        if not text or text.startswith("```") or text.endswith(":"):
            continue
        text = re.sub(r'^"+', "", re.sub(r'[",\s]+$', lambda m: "" if '"' in m.group() else m.group(), text))
        rows.append([text.replace('""', '"').strip()])
    return rows


def _right_width(reply: str, width: int) -> List[List[str]]:
    """The records of a reply that have the table's columns, read one line at a time."""
    rows = []
    for line in reply.split("\n"):
        try:
            record = next(csv.reader([line], strict=True, skipinitialspace=True), [])
        except csv.Error:
            continue
        if len(record) == width:
            rows.append(record)
    return rows


def _read_part(reply: str, parse: Callable, want: int, width: int) -> Tuple[List[List[str]], int, Optional[str]]:
    """The rows of a reply. Long texts often come with blank lines between the
    rows, which end a table for ``parse``, or with quotation marks that are not
    doubled, which are not valid CSV; each is read again before rows are lost.
    ``width`` is the table's, once it is known."""
    if width == 1:
        lines = _one_column(reply)
        if want <= len(lines) <= want + 1:
            return lines, 1, None
    best = parse(reply)
    if width > 1 and (best[2] or best[1] != width):
        # Some rows of the part have other columns; the ones that fit are kept.
        rows = _right_width(reply, width)
        return (rows, width, None) if rows else best
    if not best[2] and len(best[0]) >= want:
        return best
    closed_up = parse(re.sub(r"\n[ \t]*(?:\n[ \t]*)+", "\n", reply))
    if not closed_up[2] and (best[2] or len(closed_up[0]) > len(best[0])):
        best = closed_up
    if width == 1 and (best[2] or len(best[0]) < want):
        lines = _one_column(reply)
        if len(lines) > (0 if best[2] else len(best[0])) and len(lines) <= want + 1:
            best = lines, 1, None
    return best


def _new_rows(rows: List[List[str]], width: int, table: Table, seen: set, copies: _Copies,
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
        if (len(key) >= REPEAT_MIN_CHARS and key in seen) or copies.is_copy(row):
            continue
        seen.add(key)
        fresh.append(row)
    return fresh, None if fresh else "the model has no new rows to add"


def _expected_chars(table: Table, want: int) -> int:
    """About how long a reply of ``want`` rows should be, with room to spare."""
    per_row = table.size_bytes / len(table.rows) if table.rows else 0
    return int(want * max(per_row, 10 * table.least_words, 200 if table.rows else 2000))


def write_table(ask: Callable[..., str], parse: Callable[[str], Tuple[List[List[str]], int, Optional[str]]],
                path: str, *, description: str, filename: str, row_count: int, headers: bool = True,
                progress: Optional[Callable[[int, int], None]] = None,
                stopped: Optional[Callable[[], bool]] = None,
                sleep: Callable[[float], None] = time.sleep) -> Table:
    """Write ``row_count`` rows to ``path``.

    ``ask(prompt, most_chars)`` sends a prompt and returns the reply, which it
    may cut off past ``most_chars``; ``parse`` finds the table in it. Nothing is written until a part is usable. An error from ``ask`` is
    retried like an unusable reply and ends in ``Table.problem``.
    """
    table = Table(least_words=least_words(description))
    seen: set = set()
    copies = _Copies()
    came_short = 0        # words in the longest row of a part that was all too short
    length_tries = 0
    ideas = _Ideas(ask, description, row_count)
    names_differ = False  # every row was to have its own name
    named = False         # the subjects are names for the first column
    long_text = table.least_words >= COPY_MIN_WORDS and row_count > 1
    last_part: List[List[str]] = []
    most = LENGTH_PART if table.least_words >= COPY_MIN_WORDS else MAX_PART
    part = min(FIRST_PART, most)
    failed = 0
    while len(table.rows) < row_count:
        if stopped and stopped():
            table.stopped = True
            break
        want = min(part, row_count - len(table.rows))
        subjects = ideas.next(want, row_count - len(table.rows)) if long_text or named else []
        if named and ideas.off:
            # No new names left: the rest of the rows may repeat some.
            named = False
        want = len(subjects) or want
        problem = None
        rows: List[List[str]] = []
        width = 0
        try:
            reply = ask(_prompt(description, filename, row_count, want, headers, table, came_short, subjects, named),
                        RUNAWAY * _expected_chars(table, want))
        except Exception as e:  # noqa: BLE001 - a slow or dropped call is tried again, smaller
            problem = f"the model call failed: {e}"
            logger.warning("CSV %s: %d rows asked, %s", filename, want, problem)
            if failed + 1 < MAX_FAILED_PARTS:
                sleep(1 + failed)
        else:
            if not reply:
                problem = "the model returned an empty reply"
            else:
                rows, width, problem = _read_part(reply, parse, want, table.width)
                if not problem and not table.rows and headers and len(rows) < 2:
                    problem = "it holds a single row, where a header and at least one data row are needed"
                if problem:
                    problem = f"the model's reply is not a usable CSV table: {problem}. Its reply began: {reply[:200]!r}"
        fresh: List[List[str]] = []
        if not problem:
            header = rows[0] if headers and not table.rows else None
            data = rows[1:] if header else rows
            # Rows answer the ideas in order; when the count is off, which is which is not known.
            about = dict(zip(map(_key, data), subjects)) if len(data) == len(subjects) else {}
            if table.least_words:
                long_enough = [row for row in data if _words(row) >= table.least_words]
                if data and not long_enough and length_tries < LENGTH_TRIES:
                    # Asked again for one row, with how far off it was.
                    came_short, length_tries, part = max(map(_words, data)), length_tries + 1, 1
                    continue
                if not long_enough:
                    data = sorted(data, key=_words)[-1:]
                    table.under_length += len(data)
                else:
                    data = long_enough
            came_short = length_tries = 0
            if not table.rows:
                table.width, table.columns = width, header
            fresh, problem = _new_rows(data, width, table, seen, copies, last_part)
            rows = data
            if named:
                given = {name.lower() for name in subjects}
                fresh = [row for row in fresh if row[0].strip().lower() in given]
                problem = problem or (None if fresh else "the model did not write the rows it was given")
                ideas.done(subjects)
            else:
                ideas.done([about[_key(row)] for row in fresh if _key(row) in about] or subjects)
        if problem:
            table.problem = problem
            failed += 1
            part = max(1, want // 2)
            if failed >= MAX_FAILED_PARTS:
                break
            continue

        failed, table.problem, last_part = 0, None, rows
        fresh = fresh[:min(row_count - len(table.rows), 2 * want)]
        first = not table.rows
        text = _text(([table.columns] if first and table.columns else []) + fresh)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w" if first else "a", encoding="utf-8", newline="") as f:
            f.write(text)
        table.rows += fresh
        table.size_bytes += len(text.encode("utf-8"))
        if len(table.preview) <= 500:
            table.preview += text
        part = max(1, min(most, int(PART_CHARS * len(fresh) / max(1, len(text)))))
        if first and not long_text and row_count > NAMED_ROWS and _names_things(table):
            names_differ = named = True
            ideas = _Names(ask, description, row_count, table)
        long_text = long_text or not names_differ and sum(map(_words, fresh)) >= COPY_MIN_WORDS * len(fresh)
        if progress:
            progress(len(table.rows), row_count)
    if names_differ:
        table.repeated = len(table.rows) - len({row[0].strip().lower() for row in table.rows})
    return table
