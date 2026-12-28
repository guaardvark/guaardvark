"""generate_csv and generate_file check the model's reply before reporting success.

A stand-in LLM returns a fixed reply, so nothing here calls a model. Output goes
to a temporary folder.
"""

import sys
import types
from types import SimpleNamespace

import pytest

from backend.tools.generation_tools import (
    CSVGeneratorTool,
    FileGeneratorTool,
    _csv_table,
    _file_body,
)

TABLE = [["name", "price"], ["apple", "1"], ["pear", "2"], ["plum", "3"]]
CLEAN = "name,price\napple,1\npear,2\nplum,3"


class _LLM:
    def __init__(self, reply):
        self.reply = reply
        self.calls = 0

    def chat(self, messages):
        self.calls += 1
        return SimpleNamespace(message=SimpleNamespace(content=self.reply))


@pytest.fixture
def outputs(tmp_path, monkeypatch):
    """A temporary outputs folder, and message types that need no LLM library."""
    monkeypatch.setattr("backend.config.OUTPUT_DIR", str(tmp_path))
    fake = types.ModuleType("backend.utils.llm_service")
    fake.ChatMessage = lambda role, content: SimpleNamespace(role=role, content=content)
    fake.MessageRole = SimpleNamespace(USER="user")
    monkeypatch.setitem(sys.modules, "backend.utils.llm_service", fake)
    return tmp_path


def _csv(reply, **arguments):
    tool = CSVGeneratorTool()
    tool._llm = _LLM(reply)
    call = {"filename": "fruit.csv", "data_description": "three fruits with a price", "row_count": 3}
    call.update(arguments)
    return tool, tool.execute(**call)


def _file(reply, **arguments):
    tool = FileGeneratorTool()
    tool._llm = _LLM(reply)
    call = {"filename": "notes.md", "content_description": "A meeting notes template"}
    call.update(arguments)
    return tool, tool.execute(**call)


# --------------------------------------------------------------------------
# The table inside a reply
# --------------------------------------------------------------------------
@pytest.mark.parametrize("reply", [
    CLEAN,
    "```csv\n" + CLEAN + "\n```",
    "Here is your CSV:\n```csv\n" + CLEAN + "\n```\nLet me know if you need more!",
    "Sure, here is your CSV:\n\n" + CLEAN + "\n\nLet me know if you need more!",
    "Here is your CSV:\n" + CLEAN,
    CLEAN + "\n```",
    '"name", "price"\n"apple", "1"\n"pear", "2"\n"plum", "3"',
])
def test_the_table_is_found_without_the_text_and_fences_around_it(reply):
    rows, width, problem = _csv_table(reply)
    assert problem is None
    assert (rows, width) == (TABLE, 2)


def test_a_quoted_field_with_a_line_break_is_one_row():
    rows, width, problem = _csv_table('name,notes\napple,"crisp\nand red"\npear,soft')
    assert problem is None
    assert rows == [["name", "notes"], ["apple", "crisp\nand red"], ["pear", "soft"]]


@pytest.mark.parametrize("reply,expected", [
    ("name,price\napple,1\npear,2,extra\nplum,3", "row 3 has 3 column(s) where most rows have 2"),
    ('name,notes\napple,"He said "hi""\npear,"x"', "not valid CSV"),
    ('Here it is:\n\nname,notes\napple,"He said "hi""', "not valid CSV"),
    ("```csv\n```", "holds no rows"),
])
def test_a_reply_that_is_not_one_table_names_the_problem(reply, expected):
    _rows, _width, problem = _csv_table(reply)
    assert problem and expected in problem


# --------------------------------------------------------------------------
# generate_csv
# --------------------------------------------------------------------------
def test_generate_csv_writes_the_parsed_table_and_counts_data_rows(outputs):
    _tool, result = _csv("Here is your CSV:\n```csv\n" + CLEAN + "\n```\nLet me know!")

    assert result.success, result.error
    assert (outputs / "csv" / "fruit.csv").read_text() == CLEAN + "\n"
    assert result.output["row_count"] == 3
    assert result.output["rows_requested"] == 3
    assert result.output["column_count"] == 2
    assert result.output["columns"] == ["name", "price"]
    assert "note" not in result.output


def test_generate_csv_reports_a_short_table(outputs):
    _tool, result = _csv("name,price\napple,1", row_count=10)

    assert result.success, result.error
    assert result.output["row_count"] == 1
    assert "1 data row(s), not the 10 asked for" in result.output["note"]


def test_generate_csv_without_headers_counts_every_row(outputs):
    _tool, result = _csv("apple,1\npear,2\nplum,3", include_headers=False)

    assert result.success, result.error
    assert result.output["row_count"] == 3
    assert "columns" not in result.output


@pytest.mark.parametrize("reply,expected", [
    ("", "empty reply"),
    ("I'm sorry, but I can't help with that.", "single row"),
    ("name,price\napple,1\npear,2,extra\nplum,3", "row 3 has 3 column(s)"),
    ("```csv\n```", "holds no rows"),
])
def test_generate_csv_fails_and_writes_nothing_on_an_unusable_reply(outputs, reply, expected):
    _tool, result = _csv(reply)

    assert result.success is False
    assert expected in result.error
    assert not (outputs / "csv" / "fruit.csv").exists()


@pytest.mark.parametrize("arguments,expected", [
    ({"filename": ""}, "filename is required"),
    ({"filename": "../../x.csv"}, "relative path inside the csv outputs folder"),
    ({"filename": "/etc/x.csv"}, "relative path inside the csv outputs folder"),
    ({"filename": "sub/"}, "relative path inside the csv outputs folder"),
    ({"filename": "x.xlsx"}, "ending in .csv"),
    ({"filename": ".hidden.csv"}, "must not start with a dot"),
    ({"data_description": " "}, "data_description is required"),
    ({"row_count": 0}, "row_count must be 1 or more"),
    ({"row_count": "many"}, "row_count must be a whole number"),
])
def test_generate_csv_refuses_bad_arguments_before_the_model_runs(outputs, arguments, expected):
    tool, result = _csv(CLEAN, **arguments)

    assert result.success is False
    assert expected in result.error
    assert tool._llm.calls == 0
    assert not (outputs / "csv").exists()


def test_generate_csv_creates_folders_and_adds_the_extension(outputs):
    _tool, nested = _csv(CLEAN, filename="reports/q3/fruit.csv")
    _tool, bare = _csv(CLEAN, filename="fruit")

    assert nested.success, nested.error
    assert nested.output["filename"] == "reports/q3/fruit.csv"
    assert (outputs / "csv" / "reports" / "q3" / "fruit.csv").is_file()
    assert bare.success, bare.error
    assert bare.output["filename"] == "fruit.csv"
    assert (outputs / "csv" / "fruit.csv").is_file()


# --------------------------------------------------------------------------
# generate_file
# --------------------------------------------------------------------------
@pytest.mark.parametrize("filename,reply,expected", [
    # Markdown and text: a wrapper is removed, the file's own code blocks stay.
    ("notes.md", "# Notes", "# Notes"),
    ("notes.md", "```\n# Notes\n```", "# Notes"),
    ("notes.md", "```\n# Notes", "# Notes"),
    ("notes.md", "Sure! Here is the file:\n```markdown\n# Notes\n```", "# Notes"),
    ("notes.md", "```markdown\n# Notes\n\n```bash\nls\n```\n```\nLet me know!", "# Notes\n\n```bash\nls\n```"),
    ("notes.md", "# Notes\n\nRun:\n```bash\nls\n```\nDone.", "# Notes\n\nRun:\n```bash\nls\n```\nDone."),
    ("notes.md", "```bash\nls\n```\nThat lists files.", "```bash\nls\n```\nThat lists files."),
    ("steps.txt", "Steps:\n```\nls\n```", "Steps:\n```\nls\n```"),
    # Code and data: the first fenced block is the file.
    ("hi.py", "print('hi')", "print('hi')"),
    ("hi.py", "```python\nprint('hi')\n```", "print('hi')"),
    ("hi.py", "Here you go:\n```python\nprint('hi')\n```\nThis prints hi.", "print('hi')"),
    ("hi.py", "```python\nprint('hi')\n```\nThis prints hi.", "print('hi')"),
    ("hi.py", "```python\nprint('hi')", "print('hi')"),
    ("hi.py", "print('hi')\n```", "print('hi')"),
    ("hi.py", "```python\nprint('hi')\n```\nUsage:\n```bash\npython hi.py\n```", "print('hi')"),
    ("a.json", 'Here is the JSON:\n```json\n{"a": 1}\n```', '{"a": 1}'),
])
def test_file_body_drops_a_wrapping_fence_and_the_text_around_it(filename, reply, expected):
    assert _file_body(reply, filename) == expected


@pytest.mark.parametrize("reply,expected", [
    ("", "empty reply"),
    ("```markdown\n```", "no file content"),
])
def test_generate_file_fails_and_writes_nothing_on_an_empty_reply(outputs, reply, expected):
    _tool, result = _file(reply)

    assert result.success is False
    assert expected in result.error
    assert not (outputs / "files" / "notes.md").exists()


def test_generate_file_saves_the_content_without_the_wrapper(outputs):
    _tool, result = _file("Sure! Here is the file:\n```markdown\n# Notes\n```")

    assert result.success, result.error
    assert result.output["content"] == "# Notes"
    assert (outputs / "files" / "notes.md").read_text() == "# Notes"


def test_generate_csv_fails_when_a_long_table_ends_early_and_keeps_its_rows(outputs):
    rows = "\n".join(f"fruit number {i} with a long name,{i}" for i in range(10))
    _tool, result = _csv("name,price\n" + rows, row_count=40)

    assert result.success is False
    assert "Wrote 10 of 40 rows" in result.error and "csv/fruit.csv" in result.error
    assert len((outputs / "csv" / "fruit.csv").read_text().splitlines()) == 11


def test_generate_csv_starts_a_very_long_table_as_a_job(outputs, monkeypatch):
    sent = {}

    def request_json(method, path, payload=None, **_):
        sent.update(payload, path=path)
        return SimpleNamespace(data={"task_id": 12})

    monkeypatch.setattr("backend.utils.backend_http.request_json", request_json)
    tool, result = _csv(CLEAN, row_count=1000)

    assert result.success and "job 12" in result.output
    assert tool._llm.calls == 0
    assert sent["path"] == "/api/night-shift/jobs" and sent["when"] == "now"
    assert sent["arguments"]["row_count"] == 1000


# --------------------------------------------------------------------------
# A file written piece by piece
# --------------------------------------------------------------------------
class _StreamingLLM:
    def __init__(self, pieces):
        self.pieces = pieces

    def stream_chat(self, messages):
        for piece in self.pieces:
            yield SimpleNamespace(delta=piece)

    def chat(self, messages):
        raise AssertionError("a file waited for whole can pass the model's time limit")


def test_a_file_is_read_from_the_model_as_it_is_written(outputs):
    tool = FileGeneratorTool()
    tool._llm = _StreamingLLM(["# Moving out\n", "- 60 days", " written notice"])
    result = tool.execute(filename="list.md", content_description="A moving-out checklist")
    assert result.success
    assert (outputs / "files" / "list.md").read_text() == "# Moving out\n- 60 days written notice"


def test_stop_pressed_in_the_chat_ends_a_file_being_written(outputs, monkeypatch):
    monkeypatch.setattr("backend.services.unified_chat_engine.is_aborted", lambda session: session == "chat-1")
    tool = FileGeneratorTool()
    tool.set_context({"chat_session_id": "chat-1"})
    tool._llm = _StreamingLLM(["# Moving out\n", "- 60 days"])
    result = tool.execute(filename="list.md", content_description="A moving-out checklist")
    assert not result.success and "Stopped" in result.error
    assert not (outputs / "files" / "list.md").exists()


# --------------------------------------------------------------------------
# Documents
# --------------------------------------------------------------------------
LETTER = ("# Moving out\n\nGive **60 days** notice & keep a copy.\n\n- [ ] Clean the oven\n- Return 2 keys\n"
          "1. Zażółć gęślą jaźń\n\n---\nПривет")


def test_a_pdf_is_a_real_pdf_with_its_text(outputs):
    pytest.importorskip("reportlab")
    import pypdf
    _, result = _file(LETTER, filename="letter.pdf")
    assert result.success, result.error
    path = outputs / "files" / "letter.pdf"
    text = "\n".join(page.extract_text() for page in pypdf.PdfReader(str(path)).pages)
    for words in ("Moving out", "60 days", "notice & keep", "Clean the oven", "Return 2 keys"):
        assert words in text
    assert "**" not in text and "# " not in text
    assert "bytes" not in FileGeneratorTool().outcome_checks({}, result)[0]


def test_a_word_file_has_headings_lists_and_bold(outputs):
    import docx
    _, result = _file(LETTER, filename="letter.docx")
    assert result.success, result.error
    paragraphs = docx.Document(str(outputs / "files" / "letter.docx")).paragraphs
    assert [p.style.name for p in paragraphs[:4]] == ["Heading 1", "Normal", "Normal", "List Bullet"]
    assert paragraphs[2].text == "\u2610 Clean the oven"
    assert [r.text for r in paragraphs[1].runs if r.bold] == ["60 days"]


@pytest.mark.parametrize("name,says", [("table.xlsx", "generate_csv"), ("cover.png", "generate_image"),
                                       ("talk.pptx", ".pdf")])
def test_a_name_that_is_not_text_is_refused_before_the_model_runs(outputs, name, says):
    tool, result = _file("words", filename=name)
    assert not result.success and says in result.error
    assert tool._llm.calls == 0


def test_a_missing_document_part_is_said_before_the_model_runs(outputs, monkeypatch):
    monkeypatch.setattr("importlib.util.find_spec", lambda name, package=None: None)
    tool, result = _file("words", filename="letter.pdf")
    assert not result.success and "./start.sh" in result.error
    assert tool._llm.calls == 0


SHEET = ("1. Pack\n2. Clean\n\nCosts:\n\n1. Van\n\n| Item | Price |\n|---|---:|\n| Van | $40 |\n\n"
         "See [the lease](https://example.com/lease), *page 4*, for snake_case_name.")


def test_tables_links_and_numbers_in_a_word_file(outputs):
    import docx
    _, result = _file(SHEET, filename="sheet.docx")
    assert result.success, result.error
    document = docx.Document(str(outputs / "files" / "sheet.docx"))
    assert [p.text for p in document.paragraphs[:4]] == ["1.\tPack", "2.\tClean", "Costs:", "1.\tVan"]
    assert [[c.text for c in row.cells] for row in document.tables[0].rows] == [["Item", "Price"], ["Van", "$40"]]
    assert document.paragraphs[-1].text == ("See the lease (https://example.com/lease), page 4, for snake_case_name.")


def test_tables_and_links_in_a_pdf(outputs):
    pytest.importorskip("reportlab")
    import pypdf
    _, result = _file(SHEET, filename="sheet.pdf")
    assert result.success, result.error
    text = "\n".join(p.extract_text() for p in pypdf.PdfReader(str(outputs / "files" / "sheet.pdf")).pages)
    assert "Price" in text and "$40" in text and "(https://example.com/lease)" in text
    assert "|" not in text and "](" not in text


def test_stop_ends_a_file_before_the_models_first_word():
    import threading
    import time
    from backend.tools.generation_tools import _streamed
    loading = threading.Event()

    class Loading:
        def stream_chat(self, messages):
            loading.wait(20)
            yield SimpleNamespace(delta="late")

    began = time.monotonic()
    assert _streamed(Loading(), [], 1000, lambda: True) == ""
    assert time.monotonic() - began < 5
    loading.set()


def _chapter(number, topic):
    return (f"## Chapter {number}\n\nThis part of the handbook is about {topic}. "
            + " ".join(f"Point {i} on {topic} is worth a moment of care." for i in range(12)) + "\n\n")


def test_a_file_ends_where_the_model_starts_going_in_circles():
    from backend.tools.generation_tools import _where_it_circles
    good = "".join(_chapter(n, topic) for n, topic in enumerate(("tools", "soil", "water", "pests"), start=1))
    assert _where_it_circles(good, prose=True) is None
    looping = good + "".join(_chapter(n, "winter") for n in range(5, 9))
    end = _where_it_circles(looping, prose=True)
    assert looping[:end].count("is about winter") == 1 and looping[:end].startswith(good)
    # The same words under new numbers may be meant in data and code.
    rows = "".join(f"add_point({i}, {i * 3}, label='sample')\n" for i in range(200))
    assert _where_it_circles(rows, prose=False) is None and _where_it_circles(rows, prose=True) is not None


def test_streaming_stops_at_the_circle_and_closes_the_stream():
    from types import SimpleNamespace
    from backend.tools.generation_tools import _streamed, _where_it_circles
    sent, closed = [], []

    def stream(_messages):
        try:
            for n in range(1, 500):
                sent.append(n)
                yield SimpleNamespace(delta=_chapter(n % 10, "winter"))
        finally:
            closed.append(True)

    text = _streamed(SimpleNamespace(stream_chat=stream), [], 10**6, lambda: False, lambda t: _where_it_circles(t, True))
    assert len(sent) < 8 and closed and text.count("is about winter") == 1


def test_a_text_that_falls_apart_ends_before_the_loose_words():
    from backend.tools.generation_tools import _where_it_rambles
    good = "".join(_chapter(n, topic) for n, topic in enumerate(("tools", "soil"), start=1))
    loose = " ".join(f"word{chr(97 + i % 26)} well-being plant's" for i in range(60))
    assert _where_it_rambles(good) is None
    assert _where_it_rambles(good + "One long sentence, " + " ".join(["with"] * 40)) is None
    assert _where_it_rambles(good + "It starts well. Then " + loose) == len(good)


class _Model:
    """A model that writes ``pieces`` and says why it stopped, with the settings it was asked with."""
    def __init__(self, pieces, reason="stop", asked=None, **settings):
        self.pieces, self.reason, self.additional_kwargs = pieces, reason, settings
        self.asked = asked if asked is not None else []

    def model_copy(self, update):
        return _Model(self.pieces, self.reason, self.asked, **update["additional_kwargs"])

    def stream_chat(self, _messages):
        from types import SimpleNamespace
        self.asked.append(self.additional_kwargs)
        for i, piece in enumerate(self.pieces):
            last = i == len(self.pieces) - 1
            yield SimpleNamespace(delta=piece, raw={"done_reason": self.reason if last else None})


def _file_from(model, tmp_path, monkeypatch, name="handbook.md"):
    import backend.config as config
    from backend.tools.generation_tools import FileGeneratorTool
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    tool = FileGeneratorTool()
    tool._llm = model
    return tool.execute(filename=name, content_description="A handbook for new volunteers")


def test_a_long_file_is_written_without_penalties_on_used_words(tmp_path, monkeypatch):
    model = _Model([_chapter(1, "tools")], num_ctx=16384, repeat_penalty=1.1)
    assert _file_from(model, tmp_path, monkeypatch).success
    assert model.asked == [{"num_ctx": 16384, "repeat_penalty": 1.0, "presence_penalty": 0.0, "frequency_penalty": 0.0}]
    assert model.additional_kwargs == {"num_ctx": 16384, "repeat_penalty": 1.1}, "the shared model keeps its settings"


def test_loose_words_without_a_line_end_stop_the_file(tmp_path, monkeypatch):
    chapter = _chapter(1, "tools")
    result = _file_from(_Model([chapter] + [f"{chr(97 + i % 26)}{chr(97 + i // 26 % 26)}{chr(97 + i // 676)} " for i in range(5000)]), tmp_path, monkeypatch)
    assert result.output["content"] == chapter.strip() and "lost its way" in result.output["note"]


def test_a_file_that_ran_out_of_room_says_so(tmp_path, monkeypatch):
    chapter = _chapter(1, "tools")
    result = _file_from(_Model([chapter, "## Chapter 2\n", "This part is ab"], reason="length"), tmp_path, monkeypatch)
    assert result.output["content"] == (chapter + "## Chapter 2").strip() and "no room" in result.output["note"]
    whole = _file_from(_Model([chapter]), tmp_path, monkeypatch)
    assert "note" not in whole.output
