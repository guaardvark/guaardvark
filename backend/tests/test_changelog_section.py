"""backend/utils/changelog_section.py: one release's section of CHANGELOG.md."""

from backend.utils import changelog_section as cs

TEXT = """# Changelog

## 3.9.0 — Easy to update, easy to share

- **Updates.** One button.
  - A nested point.

```
## not a heading, it is inside a code block
```

## 3.8.0 — Earlier

- Older notes.

## 3.7.1

- A fix.
"""


def test_a_section_runs_to_the_next_release_heading():
    found = cs.section(TEXT, "3.9.0")
    assert found["version"] == "3.9.0"
    assert found["title"] == "Easy to update, easy to share"
    assert found["markdown"].startswith("- **Updates.** One button.")
    assert "## not a heading" in found["markdown"]
    assert "Older notes" not in found["markdown"]
    assert found["truncated"] is False


def test_a_heading_without_a_title_and_a_v_prefix_both_match():
    assert cs.section(TEXT, "v3.7.1") == {
        "version": "3.7.1", "title": None, "markdown": "- A fix.", "truncated": False}


def test_a_version_is_matched_whole():
    assert cs.section(TEXT, "3.7") is None
    assert cs.section(TEXT, "3.9.01") is None
    assert cs.section("## 3.9.0-rc1\n\n- x\n", "3.9.0") is None


def test_nothing_for_a_missing_version_or_no_changelog():
    assert cs.section(TEXT, "4.0.0") is None
    assert cs.section("", "3.9.0") is None
    assert cs.section(None, "3.9.0") is None
    assert cs.section(TEXT, None) is None


def test_a_very_long_section_is_cut_at_a_line_end_and_marked():
    body = "\n".join(f"- line {n}" for n in range(20000))
    found = cs.section(f"## 3.9.0\n\n{body}\n", "3.9.0")
    assert found["truncated"] is True
    assert len(found["markdown"]) <= cs.MAX_SECTION_CHARS
    assert found["markdown"].splitlines()[-1].startswith("- line ")


def test_raw_html_is_returned_as_text_for_the_interface_to_leave_unrendered():
    found = cs.section("## 3.9.0\n\n<script>alert(1)</script>\n", "3.9.0")
    assert found["markdown"] == "<script>alert(1)</script>"
