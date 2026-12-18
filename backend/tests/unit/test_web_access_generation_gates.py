"""Chat website analysis, the bulk CSV generator's web research, the
enhanced-context generator's competitor page and a queued YouTube scout all
need web access on (Settings, off by default), the check the web tools make.
With it off nothing is fetched: website analysis and the YouTube scout say how
to turn it on; the two generators go on without the web and say they did.

The fetchers are replaced, so nothing is sent; the check runs in an app
context, as it does in the backend."""

import asyncio
import re
from urllib.parse import urlsplit

import pytest
from flask import Flask

from backend.api import web_search_api
from backend.utils import bulk_csv_generator, settings_utils


@pytest.fixture
def web_access(monkeypatch):
    state = {"on": False}
    monkeypatch.setattr(settings_utils, "get_web_access", lambda: state["on"])
    with Flask(__name__).app_context():
        yield state


@pytest.fixture
def generator(monkeypatch, tmp_path):
    monkeypatch.setattr(bulk_csv_generator, "get_default_llm", lambda: None)
    fetched, searched = [], []

    def search(query, max_results=5):
        searched.append(query)
        return {"success": True, "results": [
            {"title": f"r{i}", "url": f"https://site{i}.test/page", "snippet": f"s{i}"} for i in range(max_results)]}

    def fetch(url, query=None, public_only=False):
        fetched.append((url, query, public_only))
        return {"success": True, "url": url, "title": "t", "content": "c"}

    monkeypatch.setattr(bulk_csv_generator, "perform_duckduckgo_search", search)
    monkeypatch.setattr(bulk_csv_generator, "extract_website_content", fetch)
    gen = bulk_csv_generator.BulkCSVGenerator(output_dir=str(tmp_path))
    gen.fetched, gen.searched = fetched, searched
    return gen


def test_bulk_csv_research_is_skipped_and_reported_with_web_access_off(web_access, generator, monkeypatch):
    monkeypatch.setattr(generator, "generate_bulk_csv", lambda tasks, output_filename: ("out.csv", {"total_rows": 1}))
    assert generator._gather_web_research("cooling") == ""
    _path, stats = generator.generate_bulk_csv_with_web_research(tasks=[object()], output_filename="out.csv")
    assert generator.fetched == [] and generator.searched == []
    assert stats["total_rows"] == 1 and stats["web_research_enabled"] is False
    assert stats["web_research_skipped"].startswith("Web research was skipped because web access is off")


def test_bulk_csv_research_searches_the_topic_with_web_access_on(web_access, generator):
    web_access["on"] = True
    context = generator._gather_web_research("sourdough starters", max_sources=3)
    assert generator.searched == ["sourdough starters"]
    assert [(urlsplit(url).hostname, query, public_only) for url, query, public_only in generator.fetched] == [
        (f"site{i}.test", "sourdough starters", True) for i in range(3)]
    assert context.startswith("RESEARCH CONTEXT:") and generator.web_research_skipped is None


def test_the_competitor_page_is_skipped_with_a_note_with_web_access_off(web_access, monkeypatch):
    from backend.utils import enhanced_context_csv_generator as ecg

    fetched = []

    def fetch(url, query=None, public_only=False):
        fetched.append((url, public_only))
        return {"success": True, "url": url, "title": "Guards", "content": "Grille guards for tractors."}

    monkeypatch.setattr(ecg, "extract_website_content", fetch)
    generator = ecg.EnhancedContextCSVGenerator.__new__(ecg.EnhancedContextCSVGenerator)

    off = asyncio.run(generator._analyze_competitor_content("https://competitor.example/"))
    assert off["content"] == "" and fetched == []
    assert off["skipped"].startswith("Competitor analysis was skipped because web access is off")

    web_access["on"] = True
    on = asyncio.run(generator._analyze_competitor_content("https://competitor.example/"))
    assert fetched == [("https://competitor.example/", True)] and "skipped" not in on


def test_a_youtube_scout_is_not_queued_with_web_access_off(web_access, monkeypatch):
    from backend.services.social_outreach import job_service, kill_switch

    monkeypatch.setattr(kill_switch, "is_enabled", lambda: True)
    expected = "Web search is off. Turn it on in Settings → Network Access to scout YouTube for outreach."
    with pytest.raises(RuntimeError, match=f"^{re.escape(expected)}$"):
        job_service.queue_outreach_run("youtube", keyword_profiles=["ComfyUI"])
