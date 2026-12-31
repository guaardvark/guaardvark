"""What a PDF says in a table, or in what the layout model takes for a picture, reaches the index.

Real Docling documents, built here; the converter and the PDF's own text are stand-ins, no model is loaded.
"""
from types import SimpleNamespace

import pytest

core = pytest.importorskip("docling_core.types.doc")

from backend.utils import docling_loader as loader  # noqa: E402

ROWS = [["Route", "Car fare"], ["Millport", "$31"], ["Arden Cove", "$44"]]


def _prov(page=1):
    return core.ProvenanceItem(page_no=page, bbox=core.BoundingBox(l=0, t=10, r=10, b=0), charspan=(0, 1))


def _document(in_picture=False):
    doc = core.DoclingDocument(name="ferry")
    doc.add_page(page_no=1, size=core.Size(width=100, height=100))
    if in_picture:
        picture = doc.add_picture(prov=_prov())
        for row in ROWS:
            for cell in row:
                doc.add_text(label=core.DocItemLabel.TEXT, text=cell, parent=picture, prov=_prov())
    else:
        cells = [core.TableCell(text=text, start_row_offset_idx=r, end_row_offset_idx=r + 1, start_col_offset_idx=c,
                                end_col_offset_idx=c + 1, column_header=r == 0)
                 for r, row in enumerate(ROWS) for c, text in enumerate(row)]
        doc.add_table(data=core.TableData(num_rows=3, num_cols=2, table_cells=cells), prov=_prov())
    doc.add_text(label=core.DocItemLabel.TEXT, text="Fares are for one car and its driver.", prov=_prov())
    return doc


@pytest.fixture
def load(monkeypatch, tmp_path):
    def run(doc, own_text):
        import pypdf
        page = SimpleNamespace(extract_text=lambda: own_text)
        monkeypatch.setattr(pypdf, "PdfReader", lambda path: SimpleNamespace(pages=[page]))
        monkeypatch.setattr(loader, "artifacts_path", lambda: tmp_path)
        monkeypatch.setattr(loader, "_parsed_cache_file", lambda path: None)
        monkeypatch.setattr(loader, "_release_when_idle", lambda: None)
        monkeypatch.setattr(loader, "_ocr_textless_pages", lambda *a: {})
        converter = SimpleNamespace(convert=lambda path: SimpleNamespace(document=doc))
        monkeypatch.setattr(loader, "_get_converter", lambda: converter)
        return loader.load_documents("ferry.pdf", "ferry.pdf", lambda text, metadata: SimpleNamespace(text=text, metadata=metadata))[0].text
    return run


OWN = "Route Car fare\nMillport $31\nArden Cove $44\nFares are for one car and its driver."


def test_a_table_is_kept_as_rows(load):
    text = load(_document(), OWN)
    assert "| Millport | $31 |" in text and "| Arden Cove | $44 |" in text
    assert "Fares are for one car" in text


def test_a_page_read_as_a_picture_is_taken_from_its_own_text(load):
    assert load(_document(in_picture=True), OWN) == OWN


def test_words_in_a_figure_are_kept_beside_the_text(load):
    doc = _document(in_picture=True)
    long = "The ferry runs every day of the year except January 1, in all but the highest wind. " * 4
    doc.add_text(label=core.DocItemLabel.TEXT, text=long, prov=_prov())
    text = load(doc, OWN + "\n" + long)
    assert "Millport" in text and long.strip() in text
