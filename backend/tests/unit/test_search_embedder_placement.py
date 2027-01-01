"""Where a search question is embedded when the card cannot hold the embedder
and the search reranker together (EmbeddingRouter.query_on_cpu)."""
import sys
import time
import types

import pytest

from backend.utils import embedding_router as er
from backend.utils import ollama_resource_manager as orm
from backend.utils import reranker

MODEL = "embeddinggemma-2:latest"   # 1,650 MB on the card, 35 ms a question on the CPU
RERANKER_MB = 2200


class _Machine:
    """What the decision reads: free card memory, where Ollama has the embedder, the reranker."""

    def __init__(self):
        self.free_mb = 3712
        self.entry = None
        self.reranker = {"device": None, "vram_mb": 0}
        self.wants_room = True
        self.job = False


@pytest.fixture
def machine(monkeypatch):
    m = _Machine()
    monkeypatch.setattr(orm, "_gpu_memory_mb", lambda: (m.free_mb, 16311))
    monkeypatch.setattr(orm, "loaded_entry", lambda name, tags=None: m.entry)
    monkeypatch.setattr(orm, "gpu_job_running", lambda: m.job)
    monkeypatch.setattr(orm, "_cpu_held", {})
    monkeypatch.setattr(reranker, "wants_gpu_room", lambda: m.wants_room)
    monkeypatch.setattr(reranker, "status", lambda: dict(m.reranker))
    monkeypatch.setattr(reranker, "min_free_vram_mb", lambda: RERANKER_MB)
    return m


@pytest.fixture
def router(monkeypatch):
    r = er.EmbeddingRouter.__new__(er.EmbeddingRouter)
    r.profile_config = {"gpu_enabled": True}
    r._active_model_name = MODEL
    r._placement = (0.0, False)
    r._cpu_query_at = 0.0
    r._cpu_backoff_until = 0.0
    r._cpu_query_ms = er.deque(maxlen=er._CPU_TIMINGS_KEPT)
    r._cpu_too_slow = False
    r.lock = er.threading.RLock()
    r._paths = er.threading.local()
    r._follow_saved_choice = lambda: None
    return r


def _again(router):
    router._placement = (0.0, False)
    return router.query_on_cpu()


ON_GPU = {"size": 507 << 20, "size_vram": 507 << 20}
ON_CPU = {"size": 648 << 20, "size_vram": 0}


def test_cpu_when_the_card_cannot_hold_both(machine, router):
    assert router.query_on_cpu() is True          # 3,712 free < 1,650 + 2,200


def test_gpu_when_both_fit(machine, router):
    machine.free_mb = 4098
    assert router.query_on_cpu() is False


def test_models_already_on_the_card_count_as_room(machine, router):
    machine.free_mb, machine.entry = 2062, dict(ON_GPU)   # the embedder holds 1,650 of the card
    assert router.query_on_cpu() is True
    machine.free_mb, machine.entry = 2372, dict(ON_CPU)   # the reranker holds 1,340
    machine.reranker = {"device": "cuda", "vram_mb": 1340}
    assert _again(router) is True


def test_a_model_on_the_cpu_returns_only_with_margin(machine, router):
    machine.entry = dict(ON_CPU)
    machine.free_mb = 1650 + RERANKER_MB + er.SEARCH_CPU_RETURN_MARGIN_MB - 1
    assert router.query_on_cpu() is True
    machine.free_mb += 1
    assert _again(router) is False


def test_an_unmeasured_model_stays_on_the_gpu(machine, router):
    router._active_model_name = "qwen3-embedding:4b-q4_K_M"
    assert router.query_on_cpu() is False


def test_left_alone_without_a_gpu_reranker_or_during_a_gpu_job(machine, router):
    machine.wants_room = False
    assert router.query_on_cpu() is False
    machine.wants_room, machine.job = True, True
    assert _again(router) is False


def test_cpu_only_profile_is_not_asked(machine, router):
    router.profile_config = {"gpu_enabled": False}
    assert router.query_on_cpu() is False


def test_backs_off_when_another_process_moved_it_onto_the_card(machine, router):
    assert router.query_on_cpu() is True
    router.note_query_on_cpu()
    assert orm.held_on_cpu(MODEL)
    machine.entry = dict(ON_GPU)
    machine.free_mb = 2062
    assert _again(router) is False
    assert not orm.held_on_cpu(MODEL)
    machine.entry = None
    assert _again(router) is False                 # still backing off
    router._cpu_backoff_until = time.time() - 1
    machine.free_mb = 3712
    assert _again(router) is True


def test_the_answer_is_kept_for_a_few_seconds(machine, router):
    assert router.query_on_cpu() is True
    machine.free_mb = 9000
    assert router.query_on_cpu() is True
    assert _again(router) is False


def test_a_probe_error_means_the_gpu_path(machine, router, monkeypatch):
    monkeypatch.setattr(orm, "loaded_entry", lambda name, tags=None: 1 / 0)
    assert router.query_on_cpu() is False


def test_a_held_model_is_not_moved_back_onto_the_gpu(machine, monkeypatch):
    asked = []
    monkeypatch.setattr(orm.requests, "get", lambda *a, **k: asked.append(a) or (_ for _ in ()).throw(RuntimeError))
    monkeypatch.setattr(orm, "_placement_checked", {})
    orm.hold_on_cpu(MODEL)
    assert orm.reload_onto_gpu_if_room(MODEL) is False
    assert asked == []
    orm._cpu_held[MODEL] = time.time() - orm.CPU_HOLD_S - 1
    assert not orm.held_on_cpu(MODEL)
    orm.reload_onto_gpu_if_room(MODEL)
    assert asked                                   # the usual check ran


def test_the_table_row_matches_the_longest_name():
    from backend.config import embedding_estimate
    assert embedding_estimate("embeddinggemma-2:latest")["vram_mb"] == 1650
    assert embedding_estimate("embeddinggemma:latest")["vram_mb"] == 800
    assert "cpu_query_ms" not in embedding_estimate("embeddinggemma:latest")
    assert embedding_estimate("some-other-model") == {}
    assert embedding_estimate("embeddinggemma-2-large:latest") == {}      # a longer name is another model
    assert "cpu_query_ms" not in embedding_estimate("nomic-embed-text")   # card use not measured yet


def _selector(monkeypatch, model, on_cpu):
    from backend.services.unified_chat_engine import SemanticToolSelector
    seen = []
    monkeypatch.setitem(sys.modules, "ollama",
                        types.SimpleNamespace(embeddings=lambda **kw: (seen.append(kw) or {"embedding": [1.0]})))
    noted = []
    fake = types.SimpleNamespace(_model_name=lambda: MODEL, query_on_cpu=lambda: on_cpu,
                                 note_query_on_cpu=lambda *a: noted.append(1))
    monkeypatch.setattr(er, "get_embedding_router", lambda: fake)
    sel = SemanticToolSelector.__new__(SemanticToolSelector)
    sel._embedding_model = model
    return sel, seen, noted


def test_tool_selector_embeds_the_message_where_the_search_does(monkeypatch):
    sel, seen, noted = _selector(monkeypatch, MODEL, on_cpu=True)
    sel._embed_message("examine a site")
    assert seen[-1]["options"] == {"num_gpu": 0} and noted == [1]
    sel._embed("Tool: x")                          # tool descriptions keep Ollama's placement
    assert "options" not in seen[-1]


def test_tool_selector_keeps_its_own_model_and_the_gpu_path(monkeypatch):
    sel, seen, noted = _selector(monkeypatch, "another-embedder", on_cpu=True)
    sel._embed_message("examine a site")
    assert "options" not in seen[-1] and noted == []
    sel, seen, noted = _selector(monkeypatch, MODEL, on_cpu=False)
    sel._embed_message("examine a site")
    assert "options" not in seen[-1] and noted == []


def _index_client(monkeypatch, on_cpu, router_model=MODEL):
    from backend.utils import index_embedding as ie
    fake = types.SimpleNamespace(_model_name=lambda: router_model, query_on_cpu=lambda: on_cpu,
                                 note_query_on_cpu=lambda *a: noted.append(a))
    noted = []
    monkeypatch.setattr(er, "get_embedding_router", lambda: fake)
    client = ie.IndexOllamaEmbedding(model_name="embeddinggemma-2", query_instruction="query:",
                                     ollama_additional_kwargs={"num_ctx": 2048}, keep_alive="5m")
    seen = []
    embed = lambda **kw: (seen.append(kw) or types.SimpleNamespace(embeddings=[[0.5, 0.5]]))  # noqa: E731
    object.__setattr__(client, "_client", types.SimpleNamespace(embed=embed))
    return client, seen, noted


def test_the_index_client_embeds_a_search_question_on_the_cpu(monkeypatch):
    client, seen, noted = _index_client(monkeypatch, on_cpu=True)
    assert client.get_query_embedding("what do they offer") == [0.5, 0.5]
    assert seen[-1]["options"] == {"num_ctx": 2048, "num_gpu": 0}
    assert seen[-1]["input"] == "query: what do they offer" and seen[-1]["keep_alive"] == "5m"
    assert len(noted) == 1 and noted[0][0] >= 0 and client.ollama_additional_kwargs == {"num_ctx": 2048}


def test_the_index_client_keeps_its_own_path_otherwise(monkeypatch):
    client, seen, noted = _index_client(monkeypatch, on_cpu=False)
    client.get_query_embedding("what do they offer")
    assert seen[-1]["options"] == {"num_ctx": 2048} and noted == []
    client, seen, noted = _index_client(monkeypatch, on_cpu=True, router_model="nomic-embed-text")
    client.get_query_embedding("what do they offer")
    assert seen[-1]["options"] == {"num_ctx": 2048} and noted == []


def test_the_index_client_async_question_follows_the_same_placement(monkeypatch):
    import asyncio
    client, _seen, noted = _index_client(monkeypatch, on_cpu=True)
    seen = []

    async def embed(**kw):
        seen.append(kw)
        return types.SimpleNamespace(embeddings=[[0.25]])
    object.__setattr__(client, "_async_client", types.SimpleNamespace(embed=embed))
    assert asyncio.run(client._aget_query_embedding("what do they offer")) == [0.25]
    assert seen[-1]["options"] == {"num_ctx": 2048, "num_gpu": 0} and len(noted) == 1


def test_a_batch_of_passages_asks_for_the_card_back_and_a_few_do_not(monkeypatch):
    from llama_index.embeddings.ollama import OllamaEmbedding
    client, _seen, _noted = _index_client(monkeypatch, on_cpu=True)
    asked = []
    monkeypatch.setattr(orm, "reload_onto_gpu_if_room", lambda name: asked.append(name))
    monkeypatch.setattr(OllamaEmbedding, "_get_text_embeddings", lambda self, texts: [[0.0]] * len(texts))
    client._get_text_embeddings(["p"] * (er.INDEXING_BATCH - 1))
    assert asked == []
    client._get_text_embeddings(["p"] * er.INDEXING_BATCH)
    assert asked == ["embeddinggemma-2"]


def test_no_move_when_the_reranker_would_not_fit_anyway(machine, router):
    machine.free_mb = RERANKER_MB - 1
    assert router.query_on_cpu() is False


def test_both_go_on_the_card_only_with_a_margin(machine, router):
    machine.free_mb = 1650 + RERANKER_MB + er.SEARCH_GPU_MARGIN_MB - 1
    assert router.query_on_cpu() is True
    machine.free_mb += 1
    assert _again(router) is False


def test_a_cpu_too_slow_for_questions_gives_the_model_back(machine, router):
    assert router.query_on_cpu() is True
    router.note_query_on_cpu(1600)                  # the first includes the load and is not counted
    for _ in range(er._CPU_TIMINGS_KEPT):
        assert not router._cpu_too_slow
        router.note_query_on_cpu(er.SEARCH_CPU_SLOW_MS + 50)
    assert router._cpu_too_slow and not orm.held_on_cpu(MODEL)
    assert router.query_on_cpu() is False


def test_a_fast_cpu_keeps_it(machine, router):
    for _ in range(er._CPU_TIMINGS_KEPT + 2):
        router.note_query_on_cpu(35)
    assert not router._cpu_too_slow and _again(router) is True


def _router_clients(router, monkeypatch, cpu_fails=False):
    calls = []

    def cpu(texts, prompts=None, query=False):
        calls.append("cpu")
        if cpu_fails:
            raise RuntimeError("no CPU runner")
        return [[1.0]]

    def gpu(texts, prompts=None, query=False):
        calls.append("gpu")
        return [[2.0]]
    monkeypatch.setattr(router, "_route_to_cpu", cpu)
    monkeypatch.setattr(router, "_route_to_gpu", gpu)
    return calls


def test_the_router_embeds_a_question_on_the_cpu_when_it_decides_so(machine, router, monkeypatch):
    calls = _router_clients(router, monkeypatch)
    assert router.get_query_embedding("what do they offer") == [1.0]
    assert calls == ["cpu"] and orm.held_on_cpu(MODEL)


def test_the_router_falls_back_when_the_cpu_placement_fails(machine, router, monkeypatch):
    calls = _router_clients(router, monkeypatch, cpu_fails=True)
    assert router.get_query_embedding("what do they offer") == [2.0]
    assert calls == ["cpu", "gpu"]


def test_a_few_passages_do_not_ask_for_the_card_back(machine, router, monkeypatch):
    asked = []
    monkeypatch.setattr(orm, "reload_onto_gpu_if_room", lambda name: asked.append(name))
    client = types.SimpleNamespace(get_text_embeddings=lambda texts: [[0.0]] * len(texts),
                                   get_query_embedding=lambda q: [0.0])
    monkeypatch.setattr(router, "_get_gpu_embedding", lambda prompts=None: client)
    router.latency_tracker = er.LatencyTracker()
    router._route_to_gpu(["a", "b", "c"])
    assert asked == []
    router._route_to_gpu(["p"] * er.INDEXING_BATCH)
    router._route_to_gpu(["q"], query=True)
    assert asked == [MODEL, MODEL]
