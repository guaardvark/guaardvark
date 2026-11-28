"""Enhanced chat's keyword routing (used when no intent rule is active) and the
file handlers it leads to. A message is routed to file analysis or
improvement only when it is about the person's own files, and a handler with
nothing confidently relevant hands the message back to ordinary chat."""

from unittest.mock import MagicMock

import pytest

from backend.api.enhanced_chat_api import EnhancedChatManager

# The shape of a McBeak team prompt: the member list names "Claude Code".
TEAM_PREAMBLE = (
    "You are Guaardvark, one voice in a spoken group conversation with the user "
    "and Claude Code, Grok. Answer as yourself in at most 2 short spoken sentences; "
    "you may agree or disagree with the others by name. Do not narrate tools, "
    "subagents, or your process.\n"
)


@pytest.fixture
def manager():
    return EnhancedChatManager.__new__(EnhancedChatManager)


@pytest.mark.parametrize("message", [
    TEAM_PREAMBLE + "User: Hey team, mic check. Can everybody hear me?",
    "Hey team, mic check. Can everybody hear me? Claude Code, you there?",
    "can you check the weather, I'm writing code later",
    "Claude Code, can you review what Grok just said?",
    "check my zip code for me",
    "let me check my checklist",
    "what's in the preview pane",
])
def test_ordinary_chat_is_not_file_analysis(manager, message):
    assert manager._fallback_intent_detection(message) == "general_chat", message


@pytest.mark.parametrize("message", [
    "review the code in auth.py",
    "analyze the code in settings.py",
    "analyze my repository",
    "check this file for bugs",
    "please review my uploaded documents",
    "can you inspect the codebase",
    "review what I uploaded",
    "Claude Code, review the code in backend/app.py",
])
def test_requests_about_the_library_reach_file_analysis(manager, message):
    assert manager._fallback_intent_detection(message) == "file_analysis", message


def test_improvement_needs_a_file_of_the_persons(manager):
    assert manager._fallback_intent_detection("improve my code") == "file_improvement"
    assert manager._fallback_intent_detection("fix this file please") == "file_improvement"
    # A member called Claude Code is not a file to fix.
    assert manager._fallback_intent_detection(
        TEAM_PREAMBLE + "User: Claude Code, can you fix the login bug?") == "general_chat"
    assert manager._fallback_intent_detection("I need to fix my prefix code") == "general_chat"


def test_generation_words_match_whole(manager):
    assert manager._fallback_intent_detection("create a csv file of my contacts") == "file_generation"
    assert manager._fallback_intent_detection("make a file called notes") == "file_generation"
    # "profile" holds "file", "makeup" holds "make".
    assert manager._fallback_intent_detection("create a profile for my dog") == "general_chat"
    assert manager._fallback_intent_detection("makeup tips for a profile photo") == "general_chat"
    assert manager._fallback_intent_detection("generate 500 rows in bulk as csv") == "bulk_csv_generation"
    assert manager._fallback_intent_detection("save as report.md") == "explicit_file_generation"


def _context(filename, named):
    return {
        "content": "x",
        "metadata": {"source_document": filename, "file_id": 1, "named": named,
                     "match_reasons": ["exact_filename"] if named else ["recent_upload"]},
    }


def test_file_analysis_lists_only_named_files(manager):
    manager._get_session_documents = MagicMock(return_value=[])
    manager._get_active_model = MagicMock(return_value="m")
    manager._retrieve_uploaded_files_context = MagicMock(return_value=[
        _context("auth.py", True), _context("notes.txt", False), _context("old.js", False),
    ])

    result = manager._handle_file_analysis_request("s1", "review the code in auth.py")

    assert result["file_analysis"]["documents_found"] == 1
    assert "auth.py" in result["response"] and "notes.txt" not in result["response"]


def test_file_analysis_with_nothing_named_returns_to_chat(manager):
    manager._get_session_documents = MagicMock(return_value=[])
    manager._retrieve_uploaded_files_context = MagicMock(return_value=[
        _context(f"recent_{i}.py", False) for i in range(15)
    ])
    assert manager._handle_file_analysis_request("s1", "analyze my repository") is None

    manager._retrieve_uploaded_files_context = MagicMock(return_value=[])
    assert manager._handle_file_analysis_request("s1", "analyze my repository") is None


def test_file_improvement_with_nothing_attached_returns_to_chat(manager):
    manager._get_session_documents = MagicMock(return_value=[])
    assert manager._handle_file_improvement_request("s1", "improve my code") is None


@pytest.mark.parametrize("intent,handler", [
    ("file_analysis", "_handle_file_analysis_request"),
    ("file_improvement", "_handle_file_improvement_request"),
])
def test_a_handler_with_nothing_goes_on_as_ordinary_chat(manager, intent, handler):
    manager._update_session_activity = MagicMock()
    manager._cleanup_old_sessions = MagicMock()
    manager._try_media_command = MagicMock(return_value=None)
    manager._detect_intent_with_rules = MagicMock(return_value=intent)
    setattr(manager, handler, MagicMock(return_value=None))
    manager._process_regular_chat = MagicMock(return_value={"response": "chat"})

    result = manager.process_chat_message("s1", "analyze my repository")

    getattr(manager, handler).assert_called_once()
    manager._process_regular_chat.assert_called_once()
    assert result == {"response": "chat"}
