"""Slides, books, mailboxes, notebooks and HWP files are read by our own
readers: one index document per part, and the reason when a file cannot be read.

Files are built in a temporary folder; nothing touches the network or an index."""

import json
import mailbox
import zipfile
from email.message import EmailMessage

import pytest
from llama_index.core import Document
from llama_index.core.readers import SimpleDirectoryReader

from backend.services import indexing_service as ix
from backend.utils.enhanced_file_processor import (
    FileFormat, FileProcessingError, HWPProcessor, create_file_processor,
)

CONTAINER = ('<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
             '<rootfile full-path="OEBPS/book.opf"/></rootfiles></container>')
PACKAGE = """<package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:title>Harbor Notes</dc:title><dc:creator>R. Vance</dc:creator></metadata>
<manifest><item id="two" href="text/chapter%202.xhtml"/><item id="one" href="text/one.xhtml"/>
<item id="css" href="style.css"/></manifest>
<spine><itemref idref="one"/><itemref idref="two"/></spine></package>"""


@pytest.fixture
def load(monkeypatch):
    monkeypatch.setattr(ix, "LlamaDocument", Document)
    monkeypatch.setattr(ix, "SimpleDirectoryReader", SimpleDirectoryReader)
    monkeypatch.setattr(ix, "_docling_supports", lambda extension: False)
    return lambda path: ix.get_documents_from_file(str(path))


def reason_for(load, path) -> str:
    """What the document's row says after indexing a file with nothing to index."""
    docs = load(path)
    assert docs and all(ix.is_placeholder_document(d) for d in docs)
    return ix._placeholder_reason(docs, path.name)


def write_deck(path):
    pptx = pytest.importorskip("pptx")
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches

    deck = pptx.Presentation()
    deck.core_properties.title = "Quarter review"
    first = deck.slides.add_slide(deck.slide_layouts[5])
    first.shapes.title.text = "Dock repairs"
    table = first.shapes.add_table(1, 2, Inches(1), Inches(2), Inches(4), Inches(1)).table
    table.cell(0, 0).text, table.cell(0, 1).text = "Pier 4", "done"
    first.notes_slide.notes_text_frame.text = "Ask about the crane"
    second = deck.slides.add_slide(deck.slide_layouts[5])
    second.shapes.title.text = "Costs"
    data = CategoryChartData()
    data.categories = ["May", "June"]
    data.add_series("Steel", (12, 15))
    second.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(2), Inches(4), Inches(3), data)
    group = second.shapes.add_group_shape()
    group.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1)).text_frame.text = "inside a group"
    deck.save(path)


def write_book(path, extra=()):
    with zipfile.ZipFile(path, "w") as book:
        book.writestr("mimetype", "application/epub+zip")
        book.writestr("META-INF/container.xml", CONTAINER)
        book.writestr("OEBPS/book.opf", PACKAGE)
        book.writestr("OEBPS/text/one.xhtml",
                      "<html><head><title>x</title><style>p{}</style></head><body><h1>Tide</h1>"
                      "<p>The <em>north</em>\n pier floods.</p></body></html>")
        book.writestr("OEBPS/text/chapter 2.xhtml", "<html><body><p>Second chapter.</p></body></html>")
        for name, content in extra:
            book.writestr(name, content)


@pytest.mark.parametrize("name", ["deck.pptx", "deck.pptm"])
def test_a_deck_loads_one_document_per_slide(tmp_path, load, name):
    write_deck(tmp_path / name)
    docs = load(tmp_path / name)
    assert [d.metadata["page_label"] for d in docs] == ["1", "2"]
    assert docs[0].text == "Dock repairs\nPier 4\tdone\nNotes: Ask about the crane"
    assert "Steel: May: 12.0, June: 15.0" in docs[1].text and "inside a group" in docs[1].text
    assert docs[0].metadata["title"] == "Quarter review"
    assert len({d.doc_id for d in docs}) == 2


def test_a_book_loads_its_chapters_in_reading_order(tmp_path, load):
    write_book(tmp_path / "book.epub")
    docs = load(tmp_path / "book.epub")
    assert [d.text for d in docs] == ["Tide\n\nThe north pier floods.", "Second chapter."]
    assert (docs[0].metadata["title"], docs[0].metadata["author"]) == ("Harbor Notes", "R. Vance")


def test_a_copy_protected_book_says_so_and_indexes_nothing(tmp_path, load):
    locked = ('<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
              '<CipherReference URI="OEBPS/text/one.xhtml"/></encryption>')
    write_book(tmp_path / "locked.epub", [("META-INF/encryption.xml", locked)])
    with pytest.raises(FileProcessingError, match="copy-protected"):
        create_file_processor().process_file(str(tmp_path / "locked.epub"), raise_errors=True)
    assert "(the book is copy-protected (DRM); its text cannot be read)" in reason_for(load, tmp_path / "locked.epub")


def test_a_mailbox_loads_one_document_per_message(tmp_path, load):
    box = mailbox.mbox(tmp_path / "mail.mbox")
    for subject, body, subtype in (("Crane", "It is fixed.", "plain"), ("Rates", "<p>Up <b>4%</b></p>", "html")):
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = "a@example.com", "b@example.com", subject
        message.set_content(body, subtype=subtype)
        message.add_attachment("ignored attachment", filename="x.txt")
        box.add(message)
    box.close()
    docs = load(tmp_path / "mail.mbox")
    assert len(docs) == 2
    assert "Subject: Crane" in docs[0].text and docs[0].text.endswith("It is fixed.")
    assert "4%" in docs[1].text and "<b>" not in docs[1].text
    assert not any("ignored attachment" in d.text for d in docs)


@pytest.mark.parametrize("notebook", [
    {"cells": [{"source": ["# Load\n", "text"]}, {"source": "x = 1", "outputs": [{"text": "noise"}]}]},
    {"worksheets": [{"cells": [{"source": "# Load\ntext"}, {"input": ["x = 1"]}]}]},
])
def test_a_notebook_loads_its_cells_without_outputs(tmp_path, load, notebook):
    (tmp_path / "work.ipynb").write_text(json.dumps(notebook), encoding="utf-8-sig")
    assert [d.text for d in load(tmp_path / "work.ipynb")] == ["# Load\ntext", "x = 1"]


def test_hwp_paragraphs_drop_their_control_codes():
    def record(tag, data):
        size = len(data)
        head = (tag | min(size, 0xFFF) << 20).to_bytes(4, "little")
        return head + (size.to_bytes(4, "little") if size >= 0xFFF else b"") + data

    table = b"\x0b\x00" + b"\x41\x41" * 6 + b"\x0b\x00"  # an inline object: eight units
    long = "가" * 3000
    section = (record(66, b"\x00" * 22) + record(67, "부두 ".encode("utf-16-le") + table + "수리\r".encode("utf-16-le"))
               + record(67, long.encode("utf-16-le")))
    assert HWPProcessor()._section_text(section) == "부두 수리\n" + long


@pytest.mark.parametrize("name,data,reason", [
    ("old.ppt", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 1016, "old-format PowerPoint"),
    ("bad.pptx", b"PK\x03\x04" + b"\x00" * 60, "not a readable .pptx presentation"),
    ("bad.epub", b"PK\x03\x04" + b"\x00" * 60, "not a readable .epub book"),
    ("bad.hwp", b"plain words", "not a readable .hwp document"),
    ("bad.ipynb", b"{not json", "not a readable Jupyter notebook"),
    ("empty.epub", b"", "empty (0 bytes)"),
])
def test_an_unreadable_file_gives_its_reason(tmp_path, name, data, reason):
    (tmp_path / name).write_bytes(data)
    with pytest.raises(FileProcessingError) as error:
        create_file_processor().process_file(str(tmp_path / name), raise_errors=True)
    assert reason in str(error.value)


@pytest.mark.parametrize("name", ["broken.pdf", "broken.epub", "broken.pptx", "broken.ipynb"])
def test_a_document_no_reader_opens_gives_its_reason_not_its_bytes(tmp_path, load, name):
    (tmp_path / name).write_bytes(b"%PDF-1.4\nobj << /Length 9 >> not a real document\n")
    assert "damaged or" in reason_for(load, tmp_path / name)


def test_catch_up_and_folder_import_take_every_format_a_reader_opens(monkeypatch):
    from backend.tasks.index_resume_tasks import _document_extensions

    monkeypatch.delenv("GUAARDVARK_INDEX_RESUME_EXTENSIONS", raising=False)
    assert {".pptx", ".pptm", ".epub", ".mbox", ".ipynb", ".hwp"} <= _document_extensions()
    assert ".ppt" not in _document_extensions()


def test_every_new_format_describes_itself():
    processor = create_file_processor()
    for kind in (FileFormat.PPTX, FileFormat.EPUB, FileFormat.MBOX, FileFormat.IPYNB, FileFormat.HWP):
        assert processor.get_format_info(kind)["can_process"]
