"""Enhanced chat's keyword routing (used when no intent rule is active) and the
file handlers it leads to. A message is routed to file analysis or
improvement only when it is about the person's own files, and a handler with
nothing confidently relevant hands the message back to ordinary chat."""

from datetime import datetime, timedelta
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
    "how is the code review going, Claude Code?",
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


@pytest.mark.parametrize("message", [
    "how many images can you generate a minute?",
    "how many files can I batch generate at once?",
    "how many csv rows can you generate a minute?",
    "how do I make a csv file in python?",
    "batch generate 20 images of cats",
    TEAM_PREAMBLE + "User: how many images can you generate a minute?",
])
def test_questions_and_media_batches_are_not_file_generation(manager, message):
    assert manager._fallback_intent_detection(message) == "general_chat", message


@pytest.mark.parametrize("message", [
    "generate 50 product descriptions as a csv",
    "can you generate 1,000 entries in a spreadsheet?",
    "make a spreadsheet of 20 blog post ideas",
    "create a batch of rows for a csv of test users",
])
def test_explicit_bulk_file_requests_reach_bulk_generation(manager, message):
    assert manager._fallback_intent_detection(message) == "bulk_csv_generation", message


@pytest.mark.parametrize("message", [
    "I am checking out Vue.js tonight",
    "check out Node.js and Next.js",
    "can you review ASP.NET for me",
    "analyze how React.js compares to Vue.js",
    "e.g. review it",
])
def test_framework_names_are_not_files(manager, message):
    assert manager._fallback_intent_detection(message) == "general_chat", message


@pytest.mark.parametrize("message", [
    "review next.config.js",
    "check src/App.jsx for bugs",
    "inspect vue_helpers.js",
])
def test_file_names_with_framework_words_are_still_files(manager, message):
    assert manager._fallback_intent_detection(message) == "file_analysis", message


def _attached(*names):
    return [{"id": i, "filename": n, "type": n.rsplit(".", 1)[-1], "index_status": "INDEXED"}
            for i, n in enumerate(names)]


def test_a_named_file_is_reviewed_by_chat_not_offered_a_menu(manager):
    manager._get_session_documents = MagicMock(return_value=[])
    manager._retrieve_uploaded_files_context = MagicMock()
    assert manager._handle_file_analysis_request("s1", "review the code in auth.py") is None
    # Chat reads the file itself; the handler does not look it up.
    manager._retrieve_uploaded_files_context.assert_not_called()

    manager._get_session_documents = MagicMock(return_value=_attached("auth.py", "db.py"))
    assert manager._handle_file_analysis_request("s1", "review the code in auth.py") is None


def test_one_attached_file_needs_no_menu(manager):
    manager._get_session_documents = MagicMock(return_value=_attached("auth.py"))
    assert manager._handle_file_analysis_request("s1", "analyze my uploads") is None


def test_a_vague_request_over_several_attached_files_asks_which(manager):
    manager._get_session_documents = MagicMock(return_value=_attached("auth.py", "db.py"))
    manager._get_active_model = MagicMock(return_value="m")

    result = manager._handle_file_analysis_request("s1", "analyze my uploads")

    assert result["file_analysis"]["documents_found"] == 2
    assert "auth.py" in result["response"] and "db.py" in result["response"]


def test_review_of_a_named_file_is_answered_by_chat(manager):
    manager._update_session_activity = MagicMock()
    manager._cleanup_old_sessions = MagicMock()
    manager._try_media_command = MagicMock(return_value=None)
    manager._detect_intent_with_rules = manager._fallback_intent_detection
    manager._get_session_documents = MagicMock(return_value=[])
    manager._process_regular_chat = MagicMock(return_value={"response": "auth.py hashes passwords with md5"})

    result = manager.process_chat_message("s1", "review the code in auth.py")

    assert result == {"response": "auth.py hashes passwords with md5"}
    assert manager._process_regular_chat.call_args.args[1] == "review the code in auth.py"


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


# --- whole-file chat context, against stored rows ---------------------------


@pytest.fixture
def recent_library(monkeypatch):
    """A manager over five text files, all uploaded within the hour."""
    from flask import Flask

    from backend.api import enhanced_chat_api as eca
    from backend.models import Document, db

    app = Flask(__name__)
    app.config.update(TESTING=True, SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
                      SQLALCHEMY_TRACK_MODIFICATIONS=False)
    db.init_app(app)
    monkeypatch.setattr(eca, "EnhancedRAGChunker", None)

    manager = object.__new__(eca.EnhancedChatManager)
    manager._rag_chunker = None

    recent = datetime.now() - timedelta(minutes=30)
    with app.app_context():
        db.create_all()
        for name, text in [
            ("auth.py", "def login(user, password):\n    return check(user, password)\n"),
            ("auth_helpers.py", "def check(user, password):\n    return True\n"),
            ("main.go", "package main\n"),
            ("deploy.sh", "#!/bin/sh\necho deploy\n"),
            ("notes.md", "Meeting notes: ship on Friday.\n"),
        ]:
            db.session.add(Document(filename=name, path=f"Imports/{name}", type=name.rsplit(".", 1)[-1],
                                    content=text, index_status="STORED", uploaded_at=recent))
        db.session.commit()
        yield manager
        db.session.remove()
        db.drop_all()


def _sources(contexts):
    return [c["metadata"]["source_document"] for c in contexts]


@pytest.mark.parametrize("message", [
    # "read" is inside "already", "fix" inside "prefix", "md" inside "command".
    "I already told Claude Code the prefix is wrong",
    TEAM_PREAMBLE + "User: Claude Code, what command did you run?",
    "let's go, show me something fun",
    "plan c is to read the room",
    "how is the code review going, Claude Code?",
])
def test_messages_not_about_files_pull_in_no_files(recent_library, message):
    assert recent_library._retrieve_uploaded_files_context(message, "s1") == [], message


def test_a_named_file_comes_alone_with_files_sharing_its_name(recent_library):
    contexts = recent_library._retrieve_uploaded_files_context("review the code in auth.py", "s1")
    assert _sources(contexts) == ["auth.py", "auth_helpers.py"]
    assert contexts[0]["metadata"]["named"] is True


def test_a_name_inside_another_word_is_not_a_match(recent_library):
    # "auth" is inside "author"; "notes" names notes.md.
    contexts = recent_library._retrieve_uploaded_files_context("the author of these notes wants a summary", "s1")
    assert _sources(contexts) == ["notes.md"]


def test_an_analysis_of_the_persons_files_still_reads_them(recent_library):
    contexts = recent_library._retrieve_uploaded_files_context("review my uploaded code", "s1")
    assert set(_sources(contexts)) == {"auth.py", "auth_helpers.py", "main.go", "deploy.sh", "notes.md"}


def test_a_file_type_said_of_a_file_matches_that_type(recent_library):
    contexts = recent_library._retrieve_uploaded_files_context("which of my files are in go?", "s1")
    assert _sources(contexts) == ["main.go"]
