"""docs/MODEL_LICENCES.md is generated from the license records in the model tables."""

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def gen():
    spec = importlib.util.spec_from_file_location("gen_model_licences", ROOT / "scripts" / "gen_model_licences.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def rows(gen):
    had = gen.PLUGIN_MANAGER in sys.modules
    try:
        return gen.collect()
    finally:
        # collect() puts a stub in place of the plugin manager when none is
        # loaded; other tests in the run must get the real one.
        if not had:
            sys.modules.pop(gen.PLUGIN_MANAGER, None)


def test_committed_page_matches_the_tables(gen, rows):
    assert (ROOT / "docs" / "MODEL_LICENCES.md").read_text(encoding="utf-8") == gen.render_markdown(rows)


def test_check_mode_fails_on_a_stale_page(gen, tmp_path, monkeypatch):
    stale = tmp_path / "MODEL_LICENCES.md"
    stale.write_text("# Model licenses\n", encoding="utf-8")
    monkeypatch.setattr(gen, "PAGE", stale)
    monkeypatch.setattr(gen, "ROOT", tmp_path)
    assert gen.main(["--check"]) == 1


def test_every_row_has_a_known_area_and_commercial_value(gen, rows):
    areas = {key for key, _ in gen.AREAS}
    assert rows
    for row in rows:
        assert row["area"] in areas
        assert row["record"]["commercial"] in gen.COMMERCIAL_LABEL
        assert row["name"] and row["record"]["name"]


def test_a_condition_is_printed_with_its_row(gen):
    record = {"name": "Example Community License", "url": "https://example.org/licence",
              "commercial": "conditional", "condition": "only under a revenue cap."}
    page = gen.render_markdown([{"area": "video", "name": "Example model", "record": record,
                                 "licence": record["name"]}])
    assert "Yes, with conditions: only under a revenue cap." in page
    assert "[Example Community License](https://example.org/licence)" in page


def test_html_fragment_escapes_names(gen):
    record = {"name": "A <b> license", "url": None, "commercial": "unknown", "condition": None}
    fragment = gen.render_html_body([{"area": "other", "name": "x<script>", "record": record,
                                      "licence": record["name"]}])
    assert "<script>" not in fragment and "x&lt;script&gt;" in fragment
    assert "A &lt;b&gt; license" in fragment
