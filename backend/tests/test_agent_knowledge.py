"""What an install learns is kept beside the shipped agent knowledge files, not in them."""
import json
import os
import sys

import pytest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
os.environ["GUAARDVARK_MODE"] = "test"

from backend.services import agent_knowledge

SHIPPED_RECIPES = {
    "_meta": {"description": "test"},
    "open_thing": {"description": "Open the thing", "triggers": ["^open the thing$"],
                   "steps": [{"action": "hotkey", "keys": ["ctrl", "t"]}]},
}
COMPACT = "# Agent\n- Desktop icons: Firefox, Files\n- Close Tab: Ctrl+W\n"


@pytest.fixture
def root(tmp_path, monkeypatch):
    agent = tmp_path / "data" / "agent"
    agent.mkdir(parents=True)
    (agent / "recipes.json").write_text(json.dumps(SHIPPED_RECIPES, indent=2) + "\n")
    (agent / "self_knowledge_compact.md").write_text(COMPACT)
    monkeypatch.setenv("GUAARDVARK_ROOT", str(tmp_path))
    with patch("backend.config.GUAARDVARK_ROOT", str(tmp_path)):
        yield tmp_path


def _shipped_bytes(root):
    agent = root / "data" / "agent"
    return {p.name: p.read_bytes() for p in agent.iterdir() if p.is_file()}


def test_a_learned_recipe_is_read_but_never_written_into_the_shipped_file(root):
    before = _shipped_bytes(root)
    learned = {"description": "Search for a thing", "triggers": ["^search for a thing$"],
               "steps": [{"action": "hotkey", "keys": ["ctrl", "k"]}], "_origin": "auto_induced"}

    agent_knowledge.save_local_recipe("auto_search_for_a_thing", learned)

    assert _shipped_bytes(root) == before
    library = agent_knowledge.load_recipe_library()
    assert set(library) == {"_meta", "open_thing", "auto_search_for_a_thing"}
    assert json.loads((root / "data" / "agent" / "local" / "recipes.json").read_text()) == {
        "auto_search_for_a_thing": learned}


def test_a_local_entry_for_a_shipped_recipe_is_merged_field_by_field(root):
    agent_knowledge.save_local_recipe("open_thing", {"verify_first": "check the screen first"})

    recipe = agent_knowledge.load_recipe_library()["open_thing"]

    assert recipe["verify_first"] == "check the screen first"
    assert recipe["triggers"] == ["^open the thing$"], "the shipped fields are still there"


def test_an_edit_is_applied_on_read_and_the_file_stays_as_shipped(root):
    before = _shipped_bytes(root)
    old = "- Desktop icons: Firefox, Files\n"
    new = "- Desktop icons: Firefox, Files  <!-- belief-update: 3 sessions did not see this -->\n"

    agent_knowledge.record_edit("self_knowledge_compact.md", old, new)
    agent_knowledge.record_edit("self_knowledge_compact.md", old, new)

    assert _shipped_bytes(root) == before
    text = agent_knowledge.read_text("self_knowledge_compact.md")
    assert text.count("belief-update") == 1, "recording the same edit twice keeps one"
    assert text.splitlines()[2] == "- Close Tab: Ctrl+W", "a hedge does not move the lines below it"


def test_an_edit_whose_text_left_the_default_is_skipped(root):
    agent_knowledge.record_edit("self_knowledge_compact.md", "- Close Tab: Ctrl+W\n", "- Close Tab: Ctrl+W (noted)\n")
    (root / "data" / "agent" / "self_knowledge_compact.md").write_text("# Agent\n- Close a tab with Ctrl+W\n")

    assert agent_knowledge.read_text("self_knowledge_compact.md") == "# Agent\n- Close a tab with Ctrl+W\n"


def test_recipe_notes_that_break_the_json_are_left_out(root):
    agent_knowledge.record_edit("recipes.json", '  "open_thing": {\n', '  "open_thing": {\n    not json,\n')

    assert agent_knowledge.load_recipe_library()["open_thing"]["description"] == "Open the thing"


def test_an_unreadable_local_file_is_ignored(root):
    local = root / "data" / "agent" / "local"
    local.mkdir()
    (local / "recipes.json").write_text("{not json")
    (local / "edits.json").write_text("[]")

    assert set(agent_knowledge.load_recipe_library()) == {"_meta", "open_thing"}
    assert agent_knowledge.read_text("self_knowledge_compact.md") == COMPACT


def test_the_agent_loads_learned_recipes_and_reloads_when_one_is_added(root):
    from backend.services.agent_control_service import AgentControlService
    saved = (AgentControlService._recipe_cache, AgentControlService._recipe_mtime)
    AgentControlService._recipe_cache, AgentControlService._recipe_mtime = None, 0.0
    try:
        assert set(AgentControlService._load_recipes()) == {"open_thing"}
        path = agent_knowledge.save_local_recipe("auto_other", {
            "description": "Other", "triggers": ["^other$"],
            "steps": [{"action": "hotkey", "keys": ["ctrl", "t"]}]})
        os.utime(path, (AgentControlService._recipe_mtime + 5, AgentControlService._recipe_mtime + 5))
        assert set(AgentControlService._load_recipes()) == {"open_thing", "auto_other"}
    finally:
        AgentControlService._recipe_cache, AgentControlService._recipe_mtime = saved


def test_an_approved_edit_to_a_shipped_file_lands_in_the_local_layer(root):
    from backend.services.guarded_code_service import apply_exact_replacement
    before = _shipped_bytes(root)
    old = "- Desktop icons: Firefox, Files\n"
    new = "- Desktop icons: Firefox, Files  <!-- belief-update: 3 sessions did not see this -->\n"

    result = apply_exact_replacement("data/agent/self_knowledge_compact.md", old, new,
                                     origin="approved_fix", human_approved=True, allow_reindent=False)

    assert _shipped_bytes(root) == before
    assert "data/agent/local/edits.json" in result.verification["output_summary"]
    assert "belief-update" in agent_knowledge.read_text("self_knowledge_compact.md")


def test_a_save_from_the_code_editor_still_edits_the_file(root):
    from backend.services.guarded_code_service import apply_exact_replacement

    apply_exact_replacement("data/agent/self_knowledge_compact.md", "- Close Tab: Ctrl+W\n",
                            "- Close Tab: Ctrl+W or middle-click\n", origin="code_editor")

    shipped = (root / "data" / "agent" / "self_knowledge_compact.md").read_text()
    assert "middle-click" in shipped
    assert not (root / "data" / "agent" / "local" / "edits.json").exists()


def test_only_this_installs_knowledge_files_count_as_shipped(root, tmp_path):
    assert agent_knowledge.is_shipped(root / "data" / "agent" / "recipes.json")
    assert not agent_knowledge.is_shipped(root / "data" / "agent" / "recipe_stats.json")
    assert not agent_knowledge.is_shipped(root / "data" / "agent" / "local" / "recipes.json")
    elsewhere = tmp_path / "worktree" / "data" / "agent"
    elsewhere.mkdir(parents=True)
    assert not agent_knowledge.is_shipped(elsewhere / "recipes.json")


def test_learned_strategies_ride_only_in_the_long_self_knowledge(root):
    (root / "data" / "agent" / "self_knowledge.md").write_text(
        "# Manual\n<!-- AUTO-DISTILLED STRATEGIES -->\n- shipped strategy\n")
    (root / "data" / "agent" / "self_knowledge_compact.md").write_text(
        "# Compact\n<!-- AUTO-DISTILLED STRATEGIES -->\n- compact strategy\n")
    agent_knowledge.save_learned_strategies(["- learned here"])

    assert agent_knowledge.read_text("self_knowledge.md") == (
        "# Manual\n<!-- AUTO-DISTILLED STRATEGIES -->\n- learned here\n- shipped strategy\n")
    assert "learned here" not in agent_knowledge.read_text("self_knowledge_compact.md")
    assert agent_knowledge.shipped_strategies() == ["- shipped strategy"]


def test_learned_strategies_get_their_own_section_when_the_marker_is_gone(root):
    (root / "data" / "agent" / "self_knowledge.md").write_text("# Manual\n")
    agent_knowledge.save_learned_strategies(["- learned here"])

    assert agent_knowledge.read_text("self_knowledge.md") == (
        "# Manual\n\n<!-- AUTO-DISTILLED STRATEGIES -->\n- learned here\n")
