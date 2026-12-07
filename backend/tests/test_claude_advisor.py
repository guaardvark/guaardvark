"""Tests for ClaudeAdvisorService."""
import json
import pytest
from unittest.mock import patch, MagicMock, AsyncMock


class TestClaudeAdvisorService:
    """Test the Claude Advisor Service."""

    def test_init_without_api_key(self):
        """Service should initialize gracefully without API key."""
        with patch.dict("os.environ", {}, clear=False):
            with patch.dict("os.environ", {"ANTHROPIC_API_KEY": ""}, clear=False):
                from backend.services.claude_advisor_service import ClaudeAdvisorService
                service = ClaudeAdvisorService.__new__(ClaudeAdvisorService)
                service._api_key = None
                service._client = None
                assert service.is_available() is False

    def test_init_with_api_key(self):
        """Service should initialize with API key."""
        from backend.services.claude_advisor_service import ClaudeAdvisorService
        service = ClaudeAdvisorService.__new__(ClaudeAdvisorService)
        service._api_key = "test-key"
        service._client = MagicMock()
        assert service.is_available() is True

    def test_escalate_returns_unavailable_without_key(self):
        """Escalation should return unavailable when no API key."""
        from backend.services.claude_advisor_service import ClaudeAdvisorService
        service = ClaudeAdvisorService.__new__(ClaudeAdvisorService)
        service._api_key = None
        service._client = None
        result = service.escalate("test message", [])
        assert result["available"] is False

    def test_review_change_approved(self):
        """Guardian should return approval with directive."""
        from backend.services.claude_advisor_service import ClaudeAdvisorService
        from datetime import datetime
        import threading
        service = ClaudeAdvisorService.__new__(ClaudeAdvisorService)
        service._api_key = "test-key"
        service._client = MagicMock()
        service._model = "claude-sonnet-5-5"
        service._usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        service._usage_reset_date = datetime.now().replace(day=1)
        service._monthly_budget = 1000000
        service._usage_lock = threading.Lock()

        mock_response = MagicMock()
        mock_response.content = [MagicMock(text=json.dumps({
            "approved": True,
            "suggestions": [],
            "risk_level": "low",
            "directive": "proceed",
            "reason": "Change looks safe"
        }))]
        mock_response.usage = MagicMock(input_tokens=100, output_tokens=50)
        service._client.messages.create.return_value = mock_response

        with patch("backend.services.claude_advisor_service.save_setting"):
            result = service.review_change(
                file_path="backend/services/indexing_service.py",
                current_content="def foo():\n    return 1",
                proposed_diff="- return 1\n+ return 2",
                reasoning="Fix off-by-one error"
            )
        assert result["approved"] is True
        assert result["directive"] == "proceed"

    def test_review_change_halt_directive(self):
        """Guardian should handle halt_self_improvement directive."""
        from backend.services.claude_advisor_service import ClaudeAdvisorService
        from datetime import datetime
        import threading
        service = ClaudeAdvisorService.__new__(ClaudeAdvisorService)
        service._api_key = "test-key"
        service._client = MagicMock()
        service._model = "claude-sonnet-5-5"
        service._usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        service._usage_reset_date = datetime.now().replace(day=1)
        service._monthly_budget = 1000000
        service._usage_lock = threading.Lock()

        mock_response = MagicMock()
        mock_response.content = [MagicMock(text=json.dumps({
            "approved": False,
            "suggestions": ["Do not modify security files"],
            "risk_level": "critical",
            "directive": "halt_self_improvement",
            "reason": "Attempted to modify protected security infrastructure"
        }))]
        mock_response.usage = MagicMock(input_tokens=100, output_tokens=50)
        service._client.messages.create.return_value = mock_response

        with patch("backend.services.claude_advisor_service.save_setting"):
            result = service.review_change(
                file_path="backend/services/tool_execution_guard.py",
                current_content="class Guard: pass",
                proposed_diff="- class Guard: pass\n+ class Guard: pass  # modified",
                reasoning="Optimize guard"
            )
        assert result["approved"] is False
        assert result["directive"] == "halt_self_improvement"

    @staticmethod
    def _reviewable_service(total_tokens=0, monthly_budget=1000000):
        from backend.services.claude_advisor_service import ClaudeAdvisorService
        from datetime import datetime
        import threading
        service = ClaudeAdvisorService.__new__(ClaudeAdvisorService)
        service._api_key = "test-key"
        service._client = MagicMock()
        service._model = "claude-sonnet-5-5"
        service._usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": total_tokens}
        service._usage_reset_date = datetime.now().replace(day=1)
        service._monthly_budget = monthly_budget
        service._usage_lock = threading.Lock()
        return service

    @staticmethod
    def _review(service):
        with patch("backend.services.claude_advisor_service.save_setting"):
            return service.review_change(
                file_path="backend/services/indexing_service.py",
                current_content="x = 1",
                proposed_diff="- x = 1\n+ x = 2",
                reasoning="test"
            )

    @staticmethod
    def _assert_not_reviewed(result, reason_part):
        assert result["approved"] is None
        assert result["reviewed"] is False
        assert result["directive"] == "not_reviewed"
        assert result["offline_fallback"] is True
        assert reason_part in result["reason"]

    def test_review_change_offline_fallback(self):
        """An unavailable guardian reports that no review happened."""
        from backend.services.claude_advisor_service import ClaudeAdvisorService
        service = ClaudeAdvisorService.__new__(ClaudeAdvisorService)
        service._api_key = None
        service._client = None

        result = self._review(service)
        self._assert_not_reviewed(result, "unavailable")

    def test_review_change_over_budget_is_not_reviewed(self):
        service = self._reviewable_service(total_tokens=1001, monthly_budget=1000)

        result = self._review(service)

        self._assert_not_reviewed(result, "budget")
        service._client.messages.create.assert_not_called()

    def test_review_change_unparseable_is_not_reviewed(self):
        service = self._reviewable_service()
        mock_response = MagicMock()
        mock_response.content = [MagicMock(text="looks fine to me")]
        mock_response.usage = MagicMock(input_tokens=10, output_tokens=5)
        service._client.messages.create.return_value = mock_response

        result = self._review(service)

        self._assert_not_reviewed(result, "Could not parse")

    def test_review_change_error_is_not_reviewed(self):
        service = self._reviewable_service()
        service._client.messages.create.side_effect = RuntimeError("connection reset")

        result = self._review(service)

        self._assert_not_reviewed(result, "connection reset")

    def test_review_change_that_happened_says_so(self):
        service = self._reviewable_service()
        mock_response = MagicMock()
        mock_response.content = [MagicMock(text=json.dumps({
            "approved": True, "suggestions": [], "risk_level": "low",
            "directive": "proceed", "reason": "fine",
        }))]
        mock_response.usage = MagicMock(input_tokens=10, output_tokens=5)
        service._client.messages.create.return_value = mock_response

        result = self._review(service)

        assert result["approved"] is True
        assert result["reviewed"] is True

    def test_token_usage_tracking(self):
        """Service should track token usage."""
        from backend.services.claude_advisor_service import ClaudeAdvisorService
        import threading
        service = ClaudeAdvisorService.__new__(ClaudeAdvisorService)
        service._usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        service._usage_reset_date = __import__("datetime").datetime.now().replace(day=1, hour=0, minute=0, second=0)
        service._usage_lock = threading.Lock()
        with patch("backend.services.claude_advisor_service.save_setting"):
            service._track_usage(input_tokens=100, output_tokens=50)
        assert service._usage["total_tokens"] == 150

    def test_token_budget_exceeded(self):
        """Service should refuse calls when budget is exceeded."""
        from backend.services.claude_advisor_service import ClaudeAdvisorService
        from datetime import datetime
        import threading
        service = ClaudeAdvisorService.__new__(ClaudeAdvisorService)
        service._api_key = "test-key"
        service._client = MagicMock()
        service._monthly_budget = 1000
        service._usage = {"input_tokens": 500, "output_tokens": 501, "total_tokens": 1001}
        service._usage_reset_date = datetime.now().replace(day=1)
        service._usage_lock = threading.Lock()

        result = service.escalate("test", [])
        assert result["available"] is False
        assert "budget" in result.get("reason", "").lower()

    def test_escalation_mode_loaded_from_db(self):
        """Escalation mode should be loadable via get_setting."""
        from backend.utils.settings_utils import get_setting
        from unittest.mock import patch, MagicMock
        mock_setting = MagicMock()
        mock_setting.value = "always"
        with patch("backend.utils.settings_utils.has_app_context", return_value=True):
            with patch("backend.utils.settings_utils.db") as mock_db:
                mock_db.session.get.return_value = mock_setting
                result = get_setting("claude_escalation_mode", default="manual")
                assert result == "always"

    def test_track_usage_persists_to_db(self):
        """_track_usage should call save_setting with JSON usage data."""
        from backend.services.claude_advisor_service import ClaudeAdvisorService
        from datetime import datetime
        from unittest.mock import patch
        import threading

        service = ClaudeAdvisorService.__new__(ClaudeAdvisorService)
        service._usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        service._usage_reset_date = datetime.now().replace(day=1, hour=0, minute=0, second=0)
        service._usage_lock = threading.Lock()

        with patch("backend.services.claude_advisor_service.save_setting") as mock_save:
            service._track_usage(input_tokens=100, output_tokens=50)
            assert service._usage["total_tokens"] == 150
            mock_save.assert_called_once()
            import json
            call_args = mock_save.call_args
            assert call_args[0][0] == "claude_token_usage"
            data = json.loads(call_args[0][1])
            assert data["usage"]["total_tokens"] == 150

    def test_init_loads_usage_from_db(self):
        """_load_persisted_usage should restore usage from DB."""
        import json
        from datetime import datetime
        from unittest.mock import patch

        saved = json.dumps({
            "usage": {"input_tokens": 500, "output_tokens": 200, "total_tokens": 700},
            "reset_date": "2026-03-01T00:00:00"
        })
        with patch("backend.services.claude_advisor_service.get_setting", return_value=saved):
            from backend.services.claude_advisor_service import ClaudeAdvisorService
            service = ClaudeAdvisorService.__new__(ClaudeAdvisorService)
            service._usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
            service._usage_reset_date = datetime.now().replace(day=1, hour=0, minute=0, second=0)
            service._load_persisted_usage()
            assert service._usage["total_tokens"] == 700

    def test_init_handles_corrupt_json(self):
        """Corrupt JSON in DB should not crash — resets to zero."""
        from unittest.mock import patch
        from datetime import datetime

        with patch("backend.services.claude_advisor_service.get_setting", return_value="not valid json{{{"):
            from backend.services.claude_advisor_service import ClaudeAdvisorService
            service = ClaudeAdvisorService.__new__(ClaudeAdvisorService)
            service._usage = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
            service._usage_reset_date = datetime.now().replace(day=1, hour=0, minute=0, second=0)
            service._load_persisted_usage()
            assert service._usage["total_tokens"] == 0


def test_concurrent_first_use_never_sees_a_half_built_instance(monkeypatch):
    """Two requests that construct the singleton at once (the Settings page loads
    status and usage together) must both get a usable instance."""
    import threading
    import time
    from backend.services import claude_advisor_service as mod

    def slow_get_setting(key, default=None):
        time.sleep(0.2)
        return default

    monkeypatch.setattr(mod, "get_setting", slow_get_setting)
    monkeypatch.setattr(mod.ClaudeAdvisorService, "_instance", None)
    errors, results = [], []

    def use():
        try:
            results.append(mod.ClaudeAdvisorService().get_usage())
        except Exception as e:  # the failure under test is an AttributeError here
            errors.append(e)

    threads = [threading.Thread(target=use) for _ in range(2)]
    threads[0].start()
    time.sleep(0.05)
    threads[1].start()
    for t in threads:
        t.join()
    monkeypatch.setattr(mod.ClaudeAdvisorService, "_instance", None)
    assert errors == []
    assert len(results) == 2 and results[0]["total_tokens"] == 0


def test_failed_first_build_is_retried(monkeypatch):
    from backend.services import claude_advisor_service as mod

    calls = {"n": 0}

    def flaky_get_setting(key, default=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("database not ready")
        return default

    monkeypatch.setattr(mod, "get_setting", flaky_get_setting)
    monkeypatch.setattr(mod.ClaudeAdvisorService, "_instance", None)
    with pytest.raises(RuntimeError):
        mod.ClaudeAdvisorService()
    assert mod.ClaudeAdvisorService().get_usage()["total_tokens"] == 0
    monkeypatch.setattr(mod.ClaudeAdvisorService, "_instance", None)
