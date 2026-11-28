"""Intent classification keywords match whole words, never substrings.

"now" is not in "know", "won" not in "won't", "rain" not in "train", "count"
not in "account" or "country", "list" not in "listen", "files" not in
"profiles". A keyword found inside another word sends an ordinary question
down the web-search or record-listing route.

The semantic classifier is pinned to its keyword fallback (no model on disk),
so the results do not depend on whether a trained model is installed.
"""
import pytest

from backend.services.intent_service import (
    SemanticIntentClassifier,
    find_keywords,
)
from backend.utils import intent_classifier as ic
from backend.utils.intent_classifier import IntentClassifier, IntentType


@pytest.fixture
def keyword_service(tmp_path):
    service = SemanticIntentClassifier(model_path=str(tmp_path / "no-model"))
    assert not service.is_model_loaded()
    return service


@pytest.fixture
def classifier(monkeypatch, keyword_service):
    monkeypatch.setattr(ic, "_semantic_classifier", keyword_service)
    return IntentClassifier()


class TestWholeWordKeywords:
    def test_know_is_not_now(self, classifier):
        intent, _confidence, _meta = classifier.classify_intent("do you know what a closure is?")
        assert intent == IntentType.GENERAL_CHAT

    def test_current_info_question_is_still_web_search(self, classifier):
        intent, _confidence, _meta = classifier.classify_intent("what's the latest news")
        assert intent == IntentType.WEB_SEARCH

    def test_contractions_and_longer_words_do_not_count_as_realtime(self, keyword_service):
        assert keyword_service._classify_keywords("I won't train my model") == ("general", 0.7)

    def test_only_the_whole_word_counts(self, keyword_service, classifier):
        # "won" (won't) and "rain" (train) no longer count; "today" alone is one
        # keyword, which stays at the bar classify_intent has to exceed.
        assert find_keywords(SemanticIntentClassifier._REALTIME_PATTERN, "i won't train today") == ["today"]
        _label, confidence = keyword_service._classify_keywords("I won't train today")
        assert confidence <= 0.6
        intent, _confidence, _meta = classifier.classify_intent(
            "I won't train my model today, explain overfitting")
        assert intent != IntentType.WEB_SEARCH

    @pytest.mark.parametrize("text, keyword", [
        ("i know", "now"),
        ("my account", "count"),
        ("which country", "count"),
        ("listen to this", "list"),
        ("my profiles", "files"),
        ("i won't", "won"),
        ("train it", "rain"),
    ])
    def test_keyword_inside_another_word_does_not_match(self, classifier, text, keyword):
        assert classifier._check_keywords(text, [keyword]) == (0.0, [])

    @pytest.mark.parametrize("text, keyword", [
        ("count my files", "count"),
        ("list my clients", "list"),
        ("what is today's weather", "today"),
        ("how many\nprojects", "how many"),
    ])
    def test_whole_word_still_matches(self, classifier, text, keyword):
        _confidence, found = classifier._check_keywords(text, [keyword])
        assert found == [keyword]

    def test_phrase_is_found_whole(self, classifier):
        _confidence, found = classifier._check_keywords(
            "what is the weather", ["what is the", "weather", "the"])
        assert found == ["what is the", "weather"]

    @pytest.mark.parametrize("text, keyword", [
        ("summarize the agreements", "agreement"),
        ("any matches tonight", "match"),
        ("two lists", "list"),
    ])
    def test_plural_of_a_longer_keyword_matches(self, classifier, text, keyword):
        _confidence, found = classifier._check_keywords(text, [keyword])
        assert found == [keyword]

    @pytest.mark.parametrize("text, keyword", [
        ("what is his name", "hi"),
        ("they wons", "won"),
    ])
    def test_short_keyword_takes_no_plural(self, classifier, text, keyword):
        assert classifier._check_keywords(text, [keyword]) == (0.0, [])

    def test_plural_document_question_is_still_a_document_search(self, classifier):
        intent, _confidence, _meta = classifier.classify_intent("summarize the agreements")
        assert intent == IntentType.RAG_SEARCH

    def test_country_question_is_not_a_record_count(self, classifier):
        intent, _confidence, _meta = classifier.classify_intent("how many countries are in the EU")
        assert intent != IntentType.DATABASE_QUERY


class TestDatabaseQueryNeedsVerbAndRecord:
    """The database fast path answers with a record count or listing, so it
    needs a count/list phrase and an app record noun, both as whole words."""

    @pytest.mark.parametrize("message", [
        "show me a joke",
        "list three ideas for a blog post",
        "what files do I have about taxes",
    ])
    def test_one_without_the_other_is_not_a_record_query(self, classifier, message):
        intent, _confidence, _meta = classifier.classify_intent(message)
        assert intent != IntentType.DATABASE_QUERY

    @pytest.mark.parametrize("message", [
        "how many projects do I have",
        "list my clients",
        "total number of tasks",
    ])
    def test_count_or_list_of_records_is_a_record_query(self, classifier, message):
        intent, confidence, _meta = classifier.classify_intent(message)
        assert intent == IntentType.DATABASE_QUERY
        # enhanced chat takes the fast path only above this confidence
        assert confidence > 0.6


class TestEnhancedChatSimpleMessage:
    """Simple mode skips documents, web search and the intent classifier, so
    only a whole-message greeting or acknowledgement qualifies."""

    @pytest.fixture
    def manager(self):
        from backend.api.enhanced_chat_api import EnhancedChatManager
        return EnhancedChatManager.__new__(EnhancedChatManager)

    @pytest.mark.parametrize("message", [
        "what does my lease say about pets? no dogs I hope",
        "hi, what does the handbook say about leave?",
        "sure thing, and what is the leave policy?",
    ])
    def test_greeting_word_inside_a_question_is_not_simple(self, manager, message):
        assert manager._is_simple_message(message) is False

    @pytest.mark.parametrize("message", [
        "hi", "thanks!", "Hi there!", "ok, thanks", "how are you today?",
        "thanks for your time", "what’s up?", "?!",
    ])
    def test_whole_greeting_or_acknowledgement_is_simple(self, manager, message):
        assert manager._is_simple_message(message) is True

    def test_long_run_of_greetings_is_not_simple(self, manager):
        message = "thanks " * 15
        assert len(message.strip()) >= manager._SIMPLE_MESSAGE_MAX_CHARS
        assert manager._is_simple_message(message) is False


# McBeak, the voice front end, posts its whole prompt as the message: a
# spoken-reply brief naming the other assistants (one is "Claude Code"), any
# recent turns of the others, then the person's words on the last line.
MCBEAK_TEAM = (
    "You are Guaardvark, one voice in a spoken group conversation with the user and "
    "Claude Code, Grok, Antigravity, Cursor Agent, Codex. Answer as yourself in at most "
    "3 short spoken sentences; you may agree or disagree with the others by name. "
    "Do not narrate tools, subagents, or your process.\n\nUser: "
)
MCBEAK_SOLO_AFTER_OTHERS = (
    "You are speaking out loud in a voice conversation. Answer in at most three short "
    "spoken sentences. Do not narrate tools, subagents, or your process.\n\n\n"
    "Recent conversation (other participants; your own turns are in your session):\n"
    "Grok: I can list your files and count the tasks.\n\n"
    "User, to you (Guaardvark): "
)


class TestVoiceTeamPrompts:
    @pytest.mark.parametrize("shape", [MCBEAK_TEAM, MCBEAK_SOLO_AFTER_OTHERS, ""])
    @pytest.mark.parametrize("words", [
        "how many of you are ready?",
        "list what you can do",
        "show me what you can do",
        "count off, everyone",
    ])
    def test_questions_to_the_team_are_not_record_queries(self, classifier, shape, words):
        intent, _confidence, _meta = classifier.classify_intent(shape + words)
        assert intent != IntentType.DATABASE_QUERY, shape + words

    @pytest.mark.parametrize("shape", [MCBEAK_TEAM, MCBEAK_SOLO_AFTER_OTHERS])
    def test_the_module_entry_point_agrees(self, classifier, monkeypatch, shape):
        monkeypatch.setattr(ic, "intent_classifier", classifier)
        intent, _confidence, _meta = ic.classify_user_intent(shape + "how many of you are ready?")
        assert intent != IntentType.DATABASE_QUERY
