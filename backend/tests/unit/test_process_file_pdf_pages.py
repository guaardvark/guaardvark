"""A PDF read by process_file keeps its pages: each page sits under a
'[Page N of M]' line, and read_result names the page of the lines it returns,
so an answer can cite a page of the document instead of a line of the
extraction."""

from backend.services import research_workspace as rw
from backend.tools.agent_tools.file_operation_tools import paged_text

PAGES = ["Cover\nContents", "", "The tank lost pressure.\nSee figure 4."]


def test_each_page_sits_under_its_page_line():
    text = paged_text(PAGES)
    assert text.split("\n")[0] == "[Page 1 of 3]"
    assert "[Page 2 of 3]\n\n\n[Page 3 of 3]\nThe tank lost pressure." in text


def test_a_line_is_looked_up_to_its_page():
    text = "Text of report.pdf (pdf, 3 pages, 9 words):\n\n" + paged_text(PAGES)
    starts = rw.page_starts(text)
    assert [page for _line, page in starts] == [1, 2, 3]
    assert rw.page_of(starts, 1) is None  # the header, above page 1
    assert rw.page_of(starts, starts[0][0] + 1) == 1
    assert rw.page_of(starts, starts[2][0] + 2) == 3


def test_pattern_hits_name_their_page_only_when_asked():
    text = "Text of report.pdf (pdf, 3 pages, 9 words):\n\n" + paged_text(PAGES)
    paged = rw.find_lines(text, "pressure", pages=True)
    assert paged["paged"] and "(page 3): The tank lost pressure." in paged["text"]
    plain = rw.find_lines(text, "pressure")
    assert not plain["paged"] and "(page" not in plain["text"]


def test_page_lines_are_not_reported_as_matches():
    text = paged_text(PAGES)
    assert rw.find_lines(text, "Page", pages=True)["count"] == 0


def test_text_without_page_lines_is_read_as_before():
    found = rw.find_lines("alpha\nbeta\n", "beta", pages=True)
    assert found["text"] == "2: beta" and not found["paged"]
