"""The agent loads its models before step 1, outside the 45 s a call may take (#681).

On a slow disk the first vision call of a run had to load the model too, ran
past VisionAnalyzer's 45 s timeout, and the first three steps failed with
"Ollama timed out after 45s" before the model saw a screenshot. The load now
happens once before the loop with its own limit, and does not count against
the task's timeout. Ollama is stubbed; nothing is loaded.
"""
import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
os.environ["GUAARDVARK_MODE"] = "test"

from backend.services import agent_control_service as acs  # noqa: E402
from backend.utils.vision_analyzer import VisionAnalyzer  # noqa: E402


class _Resp:
    def __init__(self, status=200):
        self.status_code = status


def _analyzer(loaded=()):
    a = VisionAnalyzer(ollama_url="http://ollama.test", default_model="seer:9b")
    a._loaded_models = lambda: list(loaded)
    return a


def test_a_model_already_in_memory_is_not_loaded_again():
    with patch("backend.utils.vision_analyzer.same_model", lambda a, b: a == b), \
         patch("requests.post") as post:
        assert _analyzer(loaded=["seer:9b"]).preload() == 0.0
    post.assert_not_called()


def test_a_model_not_in_memory_is_loaded_at_the_steps_window_with_its_own_limit():
    """Ollama loads a model again when a request asks for another num_ctx, so a
    load without one would leave the real load to step 1."""
    seen = {}

    def post(url, json=None, timeout=None):
        seen.update(url=url, json=json, timeout=timeout)
        return _Resp()

    with patch("backend.utils.vision_analyzer.request_options", lambda model: {"num_ctx": 16384}), \
         patch("requests.post", side_effect=post):
        took = _analyzer().preload("seer:9b", timeout=300)
    assert took is not None and took >= 0
    assert seen == {"url": "http://ollama.test/api/generate", "timeout": 300,
                    "json": {"model": "seer:9b", "options": {"num_ctx": 16384}}}


def test_a_load_that_fails_leaves_it_to_the_steps():
    with patch("backend.utils.vision_analyzer.request_options", lambda model: {"num_ctx": 16384}):
        with patch("requests.post", return_value=_Resp(404)):
            assert _analyzer().preload("missing:1b") is None
        with patch("requests.post", side_effect=TimeoutError("slow")):
            assert _analyzer().preload("seer:9b") is None


def test_the_run_loads_brain_and_eye_once_each():
    service = acs.AgentControlService.__new__(acs.AgentControlService)
    calls = []

    class _A:
        def preload(self, model, timeout):
            calls.append((model, timeout))
            return {"brain:9b": 12.5, "eye:2b": 0.0}[model]

    service._brain_eye = SimpleNamespace(brain="brain:9b", eye="eye:2b")
    assert service._preload_models(_A()) == 12.5
    assert calls == [("brain:9b", acs.AgentControlService.MODEL_PRELOAD_TIMEOUT_S), ("eye:2b", 300)]



def test_one_model_that_is_brain_and_eye_loads_once_and_a_failure_counts_nothing():
    service = acs.AgentControlService.__new__(acs.AgentControlService)
    calls = []

    class _A:
        def preload(self, model, timeout):
            calls.append(model)
            return None

    service._brain_eye = SimpleNamespace(brain="seer:9b", eye="seer:9b")
    assert service._preload_models(_A()) == 0.0
    assert calls == ["seer:9b"]


def test_the_loop_moves_its_start_past_the_load():
    import inspect
    source = inspect.getsource(acs.AgentControlService.execute_task)
    load = source.index("start_time += self._preload_models(analyzer)")
    assert load < source.index("for iteration in range(max_iters)")
