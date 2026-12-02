"""scripts/release.py: the parts that decide what a release says and changes.

The order of the steps is exercised against a real repository by hand (a bare
remote and a throwaway key); these cover the pure functions underneath.
"""
import importlib.util
import sys
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[2] / "scripts" / "release.py"


@pytest.fixture(scope="module")
def release():
    spec = importlib.util.spec_from_file_location("release_script", _PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["release_script"] = module
    spec.loader.exec_module(module)
    return module


CHANGELOG = """# Changelog

## 2.1.0 — Two things

- **Before you update:**
  - Run it once
    in a terminal.
- **Thing.** Adds `thing` (fixes #12), thanks for #20-#22 and #7.

## 2.0.0

- Older.
"""


def test_sections_are_split_on_version_headings(release):
    sections = release.changelog_sections(CHANGELOG)
    assert [(version, title) for version, title, _ in sections] == [("2.1.0", "Two things"), ("2.0.0", "")]
    assert sections[0][2].startswith("- **Before you update:**")
    assert "Older" not in sections[0][2]


def test_a_missing_or_empty_section_is_told_apart(release):
    assert release.changelog_section(CHANGELOG, "9.9.9") is None
    assert release.changelog_section("## 3.0.0 — Title\n\n## 2.0.0\n\n- x\n", "3.0.0") == ("Title", "")


def test_issue_refs_expand_ranges_and_mark_fixes(release):
    refs = release.issue_refs(release.changelog_section(CHANGELOG, "2.1.0")[1])
    assert refs == {7: False, 12: True, 20: False, 21: False, 22: False}


def test_an_absurd_range_is_read_as_one_issue(release):
    assert release.issue_refs("see #5-#5000") == {5: False}


def test_bullets_join_wrapped_lines_and_keep_depth(release):
    bullets = release.changelog_bullets(release.changelog_section(CHANGELOG, "2.1.0")[1])
    assert bullets[0] == (0, "**Before you update:**")
    assert bullets[1] == (1, "Run it once in a terminal.")
    assert bullets[2][0] == 0


def test_changelog_entry_escapes_and_marks_up(release):
    entry = release.site_changelog_entry("2.1.0", "2030-01-02", "- **A.** Use `x < y` now.", "https://example.invalid/r")
    assert '<span class="changelog-entry__version">v2.1.0</span>' in entry
    assert "<li><strong>A.</strong> Use <code>x &lt; y</code> now.</li>" in entry
    assert 'href="https://example.invalid/r"' in entry


def _site(tmp_path):
    (tmp_path / "download").mkdir()
    (tmp_path / "changelog").mkdir()
    (tmp_path / "index.html").write_text(
        '{"softwareVersion": "2.0.0"}\n<p>Latest release: <strong>v2.0.0</strong>, the old one.</p>\n'
        "<p>Since 1.5.0 it also does this.</p>\n", encoding="utf-8")
    (tmp_path / "download" / "index.html").write_text(
        "Download &middot; v2.0.0 &middot; MIT\nUpdated for v2.0.0 on March 3, 2029\n", encoding="utf-8")
    (tmp_path / "changelog" / "index.html").write_text(
        '<div class="changelog-entry">\n<span class="changelog-entry__version">v2.0.0</span>\n</div>\n'
        "<p>Latest is <strong>v2.0.0</strong>.</p>\n", encoding="utf-8")
    return tmp_path


def test_site_plan_rewrites_bare_versions_and_lists_sentences(release, tmp_path):
    site = _site(tmp_path)
    changes, stale = release.plan_site(site, "2.1.0", "2030-01-02", "- New.", "https://example.invalid/r")
    home = changes[site / "index.html"][0]
    assert '"softwareVersion": "2.1.0"' in home
    # A sentence describing the old release is left for a person, and reported.
    assert "<strong>v2.0.0</strong>, the old one" in home
    assert len(stale) == 1 and stale[0].startswith("index.html:2:")
    # History is not a claim about the latest version.
    assert "Since 1.5.0" in home
    download = changes[site / "download" / "index.html"][0]
    assert "Download &middot; v2.1.0" in download and "Updated for v2.1.0 on January 2, 2030" in download
    changelog = changes[site / "changelog" / "index.html"][0]
    assert changelog.index("v2.1.0</span>") < changelog.index("v2.0.0</span>")
    assert "Latest is <strong>v2.1.0</strong>" in changelog


def test_site_plan_reads_only_and_is_idempotent(release, tmp_path):
    site = _site(tmp_path)
    before = (site / "index.html").read_text(encoding="utf-8")
    changes, _ = release.plan_site(site, "2.1.0", "2030-01-02", "- New.", "https://example.invalid/r")
    assert (site / "index.html").read_text(encoding="utf-8") == before
    for path, (text, _) in changes.items():
        path.write_text(text, encoding="utf-8")
    again, _ = release.plan_site(site, "2.1.0", "2030-01-02", "- New.", "https://example.invalid/r")
    assert again == {}


def test_resume_cannot_be_a_dry_run(release, capsys):
    assert release.main(["--resume", "--dry-run"]) == 2
    assert "cannot be combined" in capsys.readouterr().out
