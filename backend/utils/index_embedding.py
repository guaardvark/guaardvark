"""The embedding client the vector index stores passages with.

``IndexOllamaEmbedding`` is ``OllamaEmbedding`` with one addition: while the
GPU Embedding plugin is switched on in Settings, passage embeddings go through
it when ``PluginEmbeddingGate`` allows (same model, probe vector matched; see
backend/utils/gpu_embedding_plugin.py). Every passage the gate refuses takes
OllamaEmbedding's own path unchanged. A search question does too, except that
it is embedded on the CPU while the card cannot hold this model beside the
search reranker (``EmbeddingRouter.query_on_cpu``).
"""

import asyncio
import logging
import threading
import time
from typing import List, Optional

from llama_index.embeddings.ollama import OllamaEmbedding

logger = logging.getLogger(__name__)

_ENABLED_TTL_S = 5.0
_enabled_lock = threading.Lock()
_enabled_cache = {"at": -_ENABLED_TTL_S, "value": False}


def _plugin_switched_on() -> bool:
    """The plugin's Settings toggle, read at most every few seconds without
    building the EmbeddingRouter."""
    now = time.monotonic()
    with _enabled_lock:
        if now - _enabled_cache["at"] >= _ENABLED_TTL_S:
            try:
                from backend.utils.gpu_embedding_plugin import plugin_enabled
                _enabled_cache["value"] = plugin_enabled()
            except Exception:
                _enabled_cache["value"] = False
            _enabled_cache["at"] = now
        return _enabled_cache["value"]


class IndexOllamaEmbedding(OllamaEmbedding):
    """OllamaEmbedding whose passage embeddings may go through the GPU Embedding plugin."""

    def _via_plugin(self, texts: List[str]) -> Optional[List[List[float]]]:
        """Vectors from the plugin, or None to embed on this client's own path."""
        if not texts or not _plugin_switched_on():
            return None
        try:
            from backend.utils.embedding_router import get_embedding_router
            router = get_embedding_router()
            gate = router.plugin_gate()
            if not gate.enabled():
                return None
        except Exception as e:
            logger.debug(f"GPU Embedding plugin gate unavailable: {e}")
            return None
        vectors = None
        try:
            own = lambda t: OllamaEmbedding._get_text_embeddings(self, t)  # noqa: E731
            if gate.usable(self.model_name, own, self._format_text):
                vectors = gate.embed(texts, self._format_text)
        except Exception as e:
            logger.warning(f"GPU Embedding plugin failed, the index embeds through Ollama: {e}")
        if vectors is None:
            gate.count(len(texts), via_plugin=False)
            router._note_path("ollama", len(texts))
            return None
        gate.count(len(texts), via_plugin=True)
        router._note_path("gpu_embedding_plugin", len(texts))
        return vectors

    def _query_on_cpu(self) -> bool:
        """Whether searches keep this client's model on the CPU now. Never raises."""
        try:
            from backend.utils.embedding_router import get_embedding_router
            from backend.utils.ollama_resource_manager import _full_model_name
            router = get_embedding_router()
            return (_full_model_name(self.model_name) == _full_model_name(router._model_name())
                    and router.query_on_cpu())
        except Exception as e:  # noqa: BLE001 - placement never fails a search
            logger.debug(f"Search question placement not decided: {e}")
            return False

    def _cpu_options(self) -> dict:
        return {**self.ollama_additional_kwargs, "num_gpu": 0}

    @staticmethod
    def _note_cpu(started: float) -> None:
        from backend.utils.embedding_router import get_embedding_router
        get_embedding_router().note_query_on_cpu((time.time() - started) * 1000)

    def _get_query_embedding(self, query: str) -> List[float]:
        if not self._query_on_cpu():
            return super()._get_query_embedding(query)
        started = time.time()
        result = self._client.embed(model=self.model_name, input=self._format_query(query),
                                    options=self._cpu_options(), keep_alive=self.keep_alive)
        self._note_cpu(started)
        return result.embeddings[0]

    async def _aget_query_embedding(self, query: str) -> List[float]:
        if not await asyncio.to_thread(self._query_on_cpu):
            return await super()._aget_query_embedding(query)
        started = time.time()
        result = await self._async_client.embed(model=self.model_name, input=self._format_query(query),
                                                options=self._cpu_options(), keep_alive=self.keep_alive)
        self._note_cpu(started)
        return result.embeddings[0]

    def _card_for_indexing(self, texts: List[str]) -> None:
        """A batch of passages is document indexing: when the model sits on the
        CPU and the card has room, unload it so this batch loads it there. A
        process that holds it on the CPU for its own searches is left alone."""
        from backend.utils.embedding_router import INDEXING_BATCH
        if len(texts) < INDEXING_BATCH:
            return
        try:
            from backend.utils.ollama_resource_manager import reload_onto_gpu_if_room
            reload_onto_gpu_if_room(self.model_name)
        except Exception as e:  # noqa: BLE001 - placement never fails indexing
            logger.debug(f"Indexing placement check failed: {e}")

    def _get_text_embedding(self, text: str) -> List[float]:
        vectors = self._via_plugin([text])
        return vectors[0] if vectors is not None else super()._get_text_embedding(text)

    def _get_text_embeddings(self, texts: List[str]) -> List[List[float]]:
        vectors = self._via_plugin(texts)
        if vectors is not None:
            return vectors
        self._card_for_indexing(texts)
        return super()._get_text_embeddings(texts)

    async def _aget_text_embedding(self, text: str) -> List[float]:
        vectors = await asyncio.to_thread(self._via_plugin, [text]) if _plugin_switched_on() else None
        return vectors[0] if vectors is not None else await super()._aget_text_embedding(text)

    async def _aget_text_embeddings(self, texts: List[str]) -> List[List[float]]:
        vectors = await asyncio.to_thread(self._via_plugin, texts) if _plugin_switched_on() else None
        return vectors if vectors is not None else await super()._aget_text_embeddings(texts)
