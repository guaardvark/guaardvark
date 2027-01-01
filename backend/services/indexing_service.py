
import datetime
import gc
import json
import hashlib
import logging
import re
import os
import time
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import List, NamedTuple, Optional, Dict, Any, Tuple

logger = logging.getLogger(__name__)

from backend.utils.experiment_context import get_experiment_config, get_active_rag_params
from backend.utils.file_kinds import PARSED_DOCUMENT_EXTENSIONS, looks_binary
from backend.services.code_retrieval import STORED_ON_DEMAND, reads_on_demand
import backend.utils.llama_index_local_config
from backend.utils.path_guard import PathEscapesRoot, contained, contained_path

# Per edge-portability audit: remove unconditional CUDA_VISIBLE_DEVICES at
# import time (causes "device 0 does not exist" on CPU/ARM boxes). Only set
# for GPU hosts. A Celery worker is left alone: the same process runs GPU
# jobs (storyboards, renders), and hiding the card when the first indexing
# task imported this module left every later GPU job in it on the CPU.
# A value already set is the launcher's choice (another card, or none at all)
# and is kept.
if (os.environ.get('CELERY_WORKER_MODE', 'false').lower() != 'true'
        and 'CUDA_VISIBLE_DEVICES' not in os.environ):
    # An AMD GPU leaves the variable unset: ROCm reads it too, and '' would hide the
    # card from this process and every process it starts (backend/utils/gpu_visibility.py).
    from backend.utils.gpu_visibility import import_time_cuda_visible_devices
    _visible = import_time_cuda_visible_devices()
    if _visible == '0':
        os.environ['CUDA_VISIBLE_DEVICES'] = '0'
        logger.info("CUDA enabled for indexing service - using GPU acceleration")
    elif _visible is None:
        logger.info("AMD GPU (ROCm) detected - leaving it visible")
    else:
        os.environ['CUDA_VISIBLE_DEVICES'] = ''
        logger.info("No NVIDIA or AMD GPU detected - indexing using CPU")
    
os.environ['TOKENIZERS_PARALLELISM'] = 'false'

os.environ['OMP_NUM_THREADS'] = '2'
os.environ['MKL_NUM_THREADS'] = '2'
os.environ['NUMEXPR_NUM_THREADS'] = '2'

if os.environ.get('CELERY_WORKER_MODE', 'false').lower() != 'true':
    # expandable_segments only off ROCm, where it corrupts results (backend/utils/alloc_conf.py).
    from backend.utils.alloc_conf import apply as _apply_alloc_conf
    _apply_alloc_conf('max_split_size_mb:512,expandable_segments:True,roundup_power2_divisions:16', override=True)
    os.environ['CUDA_LAUNCH_BLOCKING'] = '0'
    logger.info("CUDA memory management optimized for GPU acceleration")

LlamaDocument = None
ServiceContext = None
Settings = None
StorageContext = None
VectorStoreIndex = None
load_index_from_storage = None
IngestionPipeline = None
HierarchicalNodeParser = None
get_leaf_nodes = None
SimpleDirectoryReader = None
SimpleDocumentStore = None
SimpleIndexStore = None

def _validate_settings() -> bool:
    try:
        from llama_index.core import Settings
        
        if Settings.llm is None:
            logger.warning("LLM not configured in Settings")
            return False
        
        if Settings.embed_model is None:
            logger.warning("Embed model not configured in Settings")
            return False
        
        if not hasattr(Settings.llm, 'model_name') and not hasattr(Settings.llm, 'model'):
            logger.warning("LLM appears to be improperly initialized")
            return False
        
        if not hasattr(Settings.embed_model, 'model_name') and not hasattr(Settings.embed_model, 'embed_batch_size'):
            logger.warning("Embed model appears to be improperly initialized")
            return False
        
        return True
        
    except Exception as e:
        logger.error(f"Error validating LlamaIndex Settings: {e}")
        return False

def _lazy_load_llamaindex():
    global LlamaDocument, ServiceContext, Settings, StorageContext, VectorStoreIndex
    global load_index_from_storage, IngestionPipeline, HierarchicalNodeParser
    global get_leaf_nodes, SimpleDirectoryReader, SimpleDocumentStore, SimpleIndexStore
    
    if LlamaDocument is not None:
        return
    
    try:
        try:
            from backend.utils.llama_index_local_config import force_local_llama_index_config
            force_local_llama_index_config()
        except Exception as e:
            logger.error(f"Failed to force local LlamaIndex config in indexing_service: {e}")
        
        from llama_index.core import Document as LlamaDocument
        from llama_index.core import (
            ServiceContext, Settings, StorageContext, VectorStoreIndex,
            load_index_from_storage)
        from llama_index.core.ingestion import IngestionPipeline
        from llama_index.core.node_parser import (HierarchicalNodeParser,
                                                  get_leaf_nodes)
        from llama_index.core.readers import SimpleDirectoryReader
        # Only used to read plain text here: documents are read by Docling and
        # EnhancedFileProcessor, so its optional format readers are left out.
        SimpleDirectoryReader.supported_suffix_fn = dict
        from llama_index.core.storage.docstore import SimpleDocumentStore
        from llama_index.core.storage.index_store import SimpleIndexStore
        
        logger.info("Successfully loaded LlamaIndex components in CPU-only mode")
        
    except Exception as e:
        logger.error(f"Failed to load LlamaIndex components: {e}")
        raise

SimpleVectorStore = None  # Fallback store (JSON, in-memory) used when GUAARDVARK_VECTOR_STORE=simple. The default backend is pgvector — see _make_vector_store and docs/ARCHITECTURE.md.

def _lazy_load_optional_components():
    global SimpleVectorStore
    
    try:
        from llama_index.core.vector_stores import SimpleVectorStore
    except Exception:
        logger.warning("SimpleVectorStore import failed; vector store must be provided explicitly")
    
try:
    from backend.models import Document as DBDocument
    from backend.models import db
    from backend.utils.csv_chunker import parse_csv_rows
    from backend.utils.xml_sitemap_handler import parse_sitemap
    from backend.utils.unified_progress_system import get_unified_progress, ProcessType

    logger.info("Successfully imported custom parsers, db, and DBDocument model.")
except ImportError as e:
    logger.critical(
        f"Failed to import local dependencies for indexing_service: {e}.", exc_info=True
    )
    parse_csv_rows = None
    parse_sitemap = None
    DBDocument = None
    db = None

index: Optional[VectorStoreIndex] = None
storage_context: Optional[StorageContext] = None

_index_operation_lock = threading.RLock()

# --- ingest phase timing --------------------------------------------------
# Half of a measured 93-minute ingest could not be attributed to any phase: the
# only timestamps available -- progress events and `indexed_at` -- do not bracket
# parsing, and they miss the gap between documents entirely. Optimising against a
# model that explains half the clock is guesswork, so the pipeline times itself.
#
# Timings are kept in module state rather than logged, because application logging
# defaults to WARNING (BACKEND_LOG_LEVEL) and a routine measurement is not a
# warning. A benchmark harness runs in-process and reads them directly.
_LAST_PHASE_TIMINGS: Dict[str, Any] = {}



# A full gc.collect() costs roughly 250 ms in this process: the heap holds
# LlamaIndex, torch and a resident model, so the collector walks a very large
# object graph. Two unconditional calls per document made that the single largest
# fixed cost of ingesting a small file -- measured at 0.49 s of a 0.50 s document,
# dwarfing parsing, chunking and the embedding itself.
#
# Python collects cycles on its own; these calls exist for the large transient
# objects a big file leaves behind. So run them when that is actually the case,
# and otherwise amortise across a batch.
_GC_EVERY_N_DOCS = int(os.environ.get("GUAARDVARK_INDEX_GC_EVERY", "25"))
_GC_LARGE_FILE_MB = float(os.environ.get("GUAARDVARK_INDEX_GC_LARGE_MB", "1.0"))
_docs_since_gc = 0


def _maybe_collect(file_size_mb: float = 0.0) -> None:
    """Collect after a large file, or once every _GC_EVERY_N_DOCS documents."""
    global _docs_since_gc
    _docs_since_gc += 1
    if file_size_mb > _GC_LARGE_FILE_MB or _docs_since_gc >= _GC_EVERY_N_DOCS:
        _docs_since_gc = 0
        gc.collect()


@contextmanager
def _phase(name: str, into: Dict[str, float]):
    """Accumulate wall-clock milliseconds for one ingest phase."""
    t0 = time.perf_counter()
    try:
        yield
    finally:
        into[name] = into.get(name, 0.0) + (time.perf_counter() - t0) * 1000.0


def get_last_phase_timings() -> Dict[str, Any]:
    """Phase timings for the most recently indexed document."""
    return dict(_LAST_PHASE_TIMINGS)


class _EmbedClock:
    """Separates embedding time from vector-store time inside `insert_nodes`.

    LlamaIndex emits embedding start/end events around the model call, so
    subscribing is enough to split the two -- no monkeypatching, and it keeps
    working if the insert path changes underneath.
    """

    def __init__(self):
        self.ms = 0.0
        self.calls = 0
        self._starts = {}

    def handle(self, event):
        name = type(event).__name__
        if name == "EmbeddingStartEvent":
            self._starts[getattr(event, "span_id", None)] = time.perf_counter()
        elif name == "EmbeddingEndEvent":
            t0 = self._starts.pop(getattr(event, "span_id", None), None)
            if t0 is not None:
                self.ms += (time.perf_counter() - t0) * 1000.0
                self.calls += 1


# BM25 retriever cache. BM25Retriever.from_defaults() re-tokenizes the ENTIRE docstore, so
# rebuilding it on every query is expensive. Cache keyed on (id(docstore), doc_count):
# id(docstore) changes on reindex/reload, doc_count changes on in-place insert_nodes() — so
# the cache self-invalidates on both adds and reindex without instrumenting every mutation
# site. Guarded by the same _index_operation_lock as the index globals.
_bm25_cache: dict = {}  # id(docstore) -> {"doc_count": int, "top_k": int, "retriever": BM25Retriever}





# Set when an index load failed and we are serving an empty in-memory index to
# keep chat alive. Every persist checks it: writing that empty state to disk is
# how a transient read failure became permanent deletion, and an ingest arriving
# afterwards would do exactly that on the failure path's behalf.
_index_load_failed = False


def _safe_persist(ctx, persist_dir: str) -> bool:
    """Persist unless we are holding a placeholder index. Returns whether it wrote."""
    if _index_load_failed:
        logger.warning(
            "Skipping persist to %s: the loaded index is an empty placeholder after a "
            "failed load, and writing it would overwrite the real store.", persist_dir,
        )
        return False
    ctx.persist(persist_dir=persist_dir)
    return True


def _is_pgvector_store(vstore) -> bool:
    """True for the pgvector store and anything derived from it."""
    return any(cls.__name__ == "PGVectorStore" for cls in type(vstore).__mro__)


def _needs_docstore_nodes(vstore) -> bool:
    """Whether the docstore must hold node copies for retrieval to work.

    `store_nodes_override=True` mirrors every node into a SimpleDocumentStore, and
    that docstore is what `storage_context.persist()` rewrites -- in full, as JSON,
    on every ingested document. On a file-backed store it is not optional: BM25
    reads from it, and SimpleVectorStore does not keep text.

    With pgvector it is pure cost. The rows already carry their text and a tsvector,
    the keyword leg reads them straight from SQL, and the mirror only exists to be
    serialised again. Returning False here is what stops the per-document rewrite
    from growing with the corpus.
    """
    return not _is_pgvector_store(vstore)


class PostgresSparseRetriever:
    """Keyword retrieval straight from Postgres, replacing BM25 over the docstore.

    BM25Retriever reads a `SimpleDocumentStore`, which only holds nodes because
    `store_nodes_override=True` keeps it populated -- and keeping it populated is
    what forced a full rewrite of a JSON file on every ingested document. Postgres
    already maintains a `tsvector` column and a GIN index over the same rows
    (PGVectorStore is created with hybrid_search=True), so the keyword leg can be
    served from there and the docstore can go.

    Two deliberate choices about the SQL:

    `websearch_to_tsquery` rather than llama-index's own sparse path, which
    OR-joins every term and then ranks every match. On a large corpus an OR over
    common words matches a large fraction of the table, and `ORDER BY rank LIMIT k`
    has to score all of it. websearch_to_tsquery is AND-by-default and understands
    quoted phrases, so the candidate set stays small.

    `ts_rank_cd` with normalisation 34 -- that is 2 (divide by document length)
    combined with 32 (rank / (rank + 1)). The length term is the important half and
    was found the hard way: without it, a short chunk holding the answer ranks below
    eight longer near-identical siblings that mention the same words more often, and
    a planted fact inside a code block dropped out of the results entirely. Length
    normalisation is one of the things BM25 does for free; bare cover-density
    ranking does not. This is still not BM25 -- there is no IDF saturation and no
    k1/b -- but fusion min-max normalises each leg independently, so only the
    ordering matters, not the scale.

    Unlike BM25Retriever this can filter, so project scoping happens in SQL rather
    than by over-fetching and discarding afterwards.
    """

    def __init__(self, table: str, top_k: int = 10, filters: Optional[Dict[str, Any]] = None,
                 project_id=None):
        self.table = table
        self.top_k = top_k
        self.filters = filters or {}
        # A project read out of the shared table (global mode): its own rows and
        # the corpus summaries that belong to no project (project_scope_sql).
        self.project_id = project_id
        # What the last retrieve() did, for the caller's trace: the rows it
        # returned, or the error that made it return none.
        self.last_error: Optional[str] = None
        self.last_count: int = 0

    # Terms too common to be worth OR-ing over a large corpus; an OR containing one
    # of these matches most of the table and makes the ranking do all the work.
    _STOPISH = frozenset("""a an and are as at be by for from has have how in is it
        its of on or that the this to was what when where which who why with""".split())

    def _terms(self, query: str) -> List[str]:
        seen, out = set(), []
        for t in re.findall(r"[A-Za-z0-9_]{2,}", query.lower()):
            if t not in self._STOPISH and t not in seen:
                seen.add(t)
                out.append(t)
        return out[:12]

    def _rarest(self, terms: List[str], keep: int = 4) -> List[str]:
        """Order terms by how few chunks contain them, keeping the rarest.

        `ts_rank_cd` has no IDF: a match on a word in 836 chunks scores like a
        match on one in 14. Broadening a question to an OR therefore lets chunks
        stuffed with common words outrank the single chunk holding the
        distinctive term the user actually asked about -- measured on this corpus,
        "Meridian Protocol" (14 chunks) lost to "date" (836).

        Postgres cannot weight query terms, so rarity is applied by selection
        instead: count each term once against the GIN index, then keep only the
        most selective. Cheap -- a handful of index-only counts -- and it turns an
        OR over everything into an OR over the words that carry the meaning.
        """
        if len(terms) <= keep:
            return terms
        try:
            conn = _pg_connect()
            try:
                freqs = {}
                from psycopg2 import sql as pgsql
                count_stmt = pgsql.SQL(
                    "SELECT count(*) FROM {} WHERE text_search_tsv @@ to_tsquery('english', %s)"
                ).format(pgsql.Identifier(f"data_{self.table}"))
                with conn.cursor() as cur:
                    for t in terms:
                        cur.execute(count_stmt, (t,))
                        freqs[t] = cur.fetchone()[0]
            finally:
                conn.close()
        except Exception as e:
            logger.debug("Term-rarity lookup failed (%s); using query order", e)
            return terms[:keep]
        # Terms nothing matches are useless too; rank present-but-rare first.
        ranked = sorted((t for t in terms if freqs.get(t, 0) > 0), key=lambda t: freqs[t])
        return ranked[:keep] or terms[:keep]

    def _tsquery_or(self, query: str) -> Optional[str]:
        """An OR over the most selective terms, or None if nothing is left."""
        return " | ".join(self._rarest(self._terms(query))) or None

    def _run(self, match_sql: str, match_arg: str):
        where = [match_sql]
        # Placeholder order must match the statement below: the rank expression in
        # the SELECT, then the match in the WHERE, then any filters, then the limit.
        params: List[Any] = [match_arg, match_arg]
        for key, value in self.filters.items():
            where.append("metadata_->>%s = %s")
            params.extend([key, str(value)])
        if self.project_id is not None:
            scope_sql, scope_params = project_scope_sql(self.project_id)
            where.append(scope_sql)
            params.extend(scope_params)
        params.append(self.top_k)
        rank_fn = match_sql.split(" @@ ")[1].replace("%s", "%s")
        from psycopg2 import sql as pgsql
        # The table name is the one non-parameter piece; it goes through
        # Identifier so it is quoted as an identifier, never spliced as text.
        # One row per distinct text: copies of a file would otherwise fill the
        # limit with the same passage.
        stmt = pgsql.SQL(
            "SELECT node_id, text, metadata_, rank FROM ("
            "SELECT DISTINCT ON (md5(text)) node_id, text, metadata_, "
            f"ts_rank_cd(text_search_tsv, {rank_fn}, 34) AS rank "
            "FROM {} WHERE " + " AND ".join(where) +
            " ORDER BY md5(text), rank DESC) AS matched ORDER BY rank DESC LIMIT %s"
        ).format(pgsql.Identifier(f"data_{self.table}"))
        conn = _pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(stmt, params)
                return cur.fetchall()
        finally:
            conn.close()

    def _rows(self, query: str):
        """Precise first; broaden only when nothing matched at all.

        websearch_to_tsquery is AND-by-default, which is the right default at scale:
        an OR over common words matches a large fraction of the table and forces the
        ranker to score all of it.

        Broadening to an OR looks like an obvious improvement -- it turns one hit into
        eight -- and measurably makes retrieval worse. The vector leg already supplies
        recall; what fusion needs from the keyword leg is precision. Eight loosely
        matched chunks crowd out the one the vector leg ranked correctly, and on the
        validation corpus that cost a planted fact that had been returned at rank 1
        (a value inside a code block, whose near-identical sibling chunks all score
        similarly on the broadened query).

        So the OR is a fallback for "no keyword match at all", not a way to fill the
        result list.
        """
        rows = self._run("text_search_tsv @@ websearch_to_tsquery('english', %s)", query)
        if rows:
            return rows
        named = self._named_rows(query)
        or_query = self._tsquery_or(query)
        if not or_query:
            return named
        try:
            broadened = self._run("text_search_tsv @@ to_tsquery('english', %s)", or_query)
        except Exception as e:
            logger.debug("Sparse OR broadening failed (%s); keeping strict results", e)
            return named
        if not named:
            return broadened
        # Passages holding a name from the question rank above the loose matches.
        top = max((float(r[3] or 0.0) for r in broadened), default=0.0)
        seen = {r[0] for r in named}
        merged = [(nid, text, meta, top + float(rank or 0.0)) for nid, text, meta, rank in named]
        merged += [r for r in broadened if r[0] not in seen]
        return merged[:self.top_k]

    def _named_rows(self, query: str):
        """Passages that contain, word for word, a name the question uses: quoted
        text, a run of capitalised words, a file- or site-like token. A question
        is rarely matched whole ("What does AV Rule 189 restrict?"), while the
        name inside it ("AV Rule 189") is exactly what the passage says."""
        try:
            from backend.services.library_service import named_things
            names = named_things(query)
        except Exception:
            return []
        found: Dict[str, list] = {}
        for name in names:
            try:
                rows = self._run("text_search_tsv @@ phraseto_tsquery('english', %s)", name)
            except Exception as e:
                logger.debug("Name lookup failed for %r (%s)", name, e)
                continue
            for node_id, text, meta, rank in rows:
                entry = found.setdefault(node_id, [node_id, text, meta, 0.0, 0])
                entry[3] = max(entry[3], float(rank or 0.0))
                entry[4] += 1
        # A passage holding two of the names beats one holding either.
        ordered = sorted(found.values(), key=lambda e: (e[4], e[3]), reverse=True)
        return [(e[0], e[1], e[2], e[4] - 1 + e[3]) for e in ordered[:self.top_k]]

    def retrieve(self, query) -> List[Any]:
        from llama_index.core.schema import NodeWithScore, TextNode
        text = query if isinstance(query, str) else getattr(query, "query_str", str(query))
        self.last_error, self.last_count = None, 0
        if not (text or "").strip():
            return []
        try:
            rows = self._rows(text)
        except Exception as e:
            logger.warning("Sparse (postgres) retrieval failed: %s", e)
            self.last_error = f"{e.__class__.__name__}: {str(e)[:160]}"
            return []
        self.last_count = len(rows)
        out = []
        for node_id, node_text, meta, rank in rows:
            meta = meta if isinstance(meta, dict) else (json.loads(meta) if meta else {})
            meta.pop("_node_content", None)
            meta.pop("_node_type", None)
            out.append(NodeWithScore(
                node=TextNode(id_=node_id, text=node_text or "", metadata=meta),
                score=float(rank or 0.0),
            ))
        return out

    # QueryFusionRetriever calls both of these.
    def _retrieve(self, query) -> List[Any]:
        return self.retrieve(query)

    async def _aretrieve(self, query) -> List[Any]:
        return self.retrieve(query)

    async def aretrieve(self, query) -> List[Any]:
        return self.retrieve(query)



def project_scope_sql(project_id):
    """WHERE clause (and its parameters) for one project read out of the shared
    vector table: its own rows, and RAPTOR summaries that carry no project, which
    describe the whole corpus and are meant to answer project questions too."""
    return (
        "(metadata_->>'project_id' = %s OR (metadata_->>'content_type' = 'raptor_summary' "
        "AND metadata_->>'project_id' IS NULL))",
        [str(project_id)],
    )


def in_project_scope(metadata: Optional[Dict[str, Any]], project_id) -> bool:
    """project_scope_sql for a node already retrieved."""
    md = metadata or {}
    if str(md.get("project_id")) == str(project_id):
        return True
    return md.get("content_type") == "raptor_summary" and md.get("project_id") in (None, "")


def _get_sparse_retriever(storage_ctx, top_k: int, project_id=None, profile: Optional[str] = None):
    """The keyword leg: Postgres full-text when available, BM25 as the fallback.

    Returns None when neither can serve, which the caller treats as "vector only"
    and records in the trace -- a silently missing leg would look like a relevance
    regression rather than a missing retriever.
    """
    table = None
    scope = _store_scope(project_id)
    try:
        # The table the vector leg reads: the project's own in per-project mode,
        # the shared one otherwise. Keyed by the raw project id it named a
        # per-project table that global mode (the default) never creates, every
        # query failed, and the leg returned nothing.
        table = resolve_existing_vector_table(scope, profile)
    except Exception:
        table = None
    if table:
        # In its own table a project needs no filter: scope is the table. Read
        # from the shared table it is filtered to its rows plus the corpus
        # summaries that belong to no project (project_scope_sql).
        return PostgresSparseRetriever(
            table, top_k=top_k,
            project_id=project_id if (project_id is not None and scope is None) else None)

    # File-backed store: fall back to the docstore-driven BM25.
    try:
        return _get_cached_bm25_retriever(storage_ctx.docstore, top_k)
    except Exception:
        return None


def _get_cached_bm25_retriever(docstore, similarity_top_k: int):
    """Return a cached BM25Retriever for this docstore, rebuilding only when the docstore
    object identity or its document count changes. Returns None if BM25 is unavailable."""
    try:
        from llama_index.retrievers.bm25 import BM25Retriever
    except Exception as e:
        # Not just ImportError: bm25s imports jax at module scope and guards only
        # (ImportError, RuntimeError), so a jax/numpy ABI mismatch surfaces here as
        # AttributeError. Catching narrowly is how hybrid search died unnoticed.
        logger.warning(
            "BM25 unavailable (%s: %s) — hybrid search will degrade to vector-only",
            e.__class__.__name__, str(e)[:160],
        )
        return None
    try:
        doc_count = len(getattr(docstore, "docs", {}) or {})
    except Exception:
        doc_count = -1
    ds_id = id(docstore)
    with _index_operation_lock:
        cached = _bm25_cache.get(ds_id)
        if cached and cached["doc_count"] == doc_count and cached["top_k"] == similarity_top_k:
            return cached["retriever"]
        retriever = BM25Retriever.from_defaults(docstore=docstore, similarity_top_k=similarity_top_k)
        _bm25_cache[ds_id] = {"doc_count": doc_count, "top_k": similarity_top_k, "retriever": retriever}
        return retriever


def _adaptive_alpha(query: str, base_alpha: float) -> float:
    """Query-aware hybrid weight (vector weight). Keyword/identifier/quoted/short queries
    lean toward BM25 (lower vector weight); long prose leans toward vector. `base_alpha`
    (the env GUAARDVARK_HYBRID_SEARCH_ALPHA) is the anchor/override. Pure CPU heuristic —
    calibrate the bands with the RAG eval harness."""
    import re
    q = (query or "").strip()
    n = len(q.split())
    keywordish = (
        n <= 3
        or '"' in q or "'" in q
        or bool(re.search(r"[A-Za-z0-9_]+\.[A-Za-z0-9_]+", q))   # dotted.path
        or bool(re.search(r"[a-z0-9]_[a-z0-9]", q))              # snake_case
        or bool(re.search(r"[a-z][A-Z]", q))                      # camelCase
    )
    if keywordish:
        return max(0.1, min(base_alpha, 0.25))
    if n >= 12:  # long prose → lean vector
        return min(0.7, max(base_alpha, 0.55))
    return base_alpha


def _mmr_rerank(results: list, top_k: int = 8, lambda_: float = 0.7) -> list:
    """CPU-only MMR over the top retrieval candidates: retrieval score against
    token-Jaccard overlap, to demote near-redundant chunks. Zero VRAM, no model — safe
    on CPU/Pi. On any failure returns `results` as-is.

    Candidates the cross-encoder scored are returned unchanged: its order is final. No
    diversity reordering measured after it improved on that order (graded nDCG@5 and
    alpha-nDCG@5, three embedding models), and min-max-normalised MMR put related
    passages below unrelated ones. Near-copies are removed before the cross-encoder, by
    deduplicate_chunks."""
    try:
        if not results or len(results) <= 2:
            return results
        if any(isinstance(r, dict) and r.get("rerank_score") is not None for r in results[:top_k]):
            return results
        import re as _re
        working = results[:top_k]
        tail = results[top_k:]

        def _rel_score(r):
            if not isinstance(r, dict):
                return 0.0
            return float(r.get("score", 0.0) or 0.0)

        scores = [_rel_score(r) for r in working]
        lo, hi = min(scores), max(scores)
        span = (hi - lo) or 1.0
        rel = [(s - lo) / span for s in scores]  # normalize relevance to [0,1]

        def _toks(r):
            t = r.get("text", "") if isinstance(r, dict) else ""
            return set(_re.findall(r"[a-z0-9]+", t.lower()))
        tok_sets = [_toks(r) for r in working]

        def _jacc(a, b):
            if not a or not b:
                return 0.0
            union = len(a | b)
            return (len(a & b) / union) if union else 0.0

        remaining = list(range(len(working)))
        first = max(remaining, key=lambda i: rel[i])
        selected = [first]
        remaining.remove(first)
        while remaining:
            best_i, best_mmr = None, None
            for i in remaining:
                max_sim = max((_jacc(tok_sets[i], tok_sets[j]) for j in selected), default=0.0)
                mmr = lambda_ * rel[i] - (1.0 - lambda_) * max_sim
                if best_mmr is None or mmr > best_mmr:
                    best_mmr, best_i = mmr, i
            selected.append(best_i)
            remaining.remove(best_i)

        return [working[i] for i in selected] + tail
    except Exception as e:
        logger.debug(f"MMR rerank skipped: {e}")
        return results


def _under_resource_pressure() -> bool:
    """True when running the vector (embedding) leg of retrieval is risky right now: GPU
    present but VRAM headroom low, OR no GPU and system RAM is low. Callers fall back to
    BM25-only (CPU, no embedding) instead of thrashing. Best-effort → False if undeterminable."""
    try:
        from backend.services.gpu_resource_coordinator import has_gpu, get_available_vram
        if has_gpu():
            info = get_available_vram()
            if info.get("success"):
                return info.get("available_mb", 0) < int(os.environ.get("GUAARDVARK_RAG_MIN_VRAM_MB", "1500"))
            return False
        import psutil
        return psutil.virtual_memory().percent >= float(os.environ.get("GUAARDVARK_RAG_MAX_RAM_PCT", "92"))
    except Exception:
        return False


def _query_embedder_resident() -> bool:
    """True when the active embedding model is already loaded in Ollama, so
    embedding a query takes no new VRAM. False when it is not, when it is not an
    Ollama model, or when Ollama cannot say."""
    try:
        from backend.config import get_active_embedding_model
        from backend.utils.ollama_resource_manager import resident_entry
        return resident_entry(get_active_embedding_model()) is not None
    except Exception:
        return False


# Query-embedding cache: (model, query) -> (vector, ts). Repeated/identical retrieval queries
# skip the embed call. Bounded LRU + TTL; keyed by active model so a model change can't serve
# stale vectors. Helps CPU-only hosts most (where embedding is slowest).
import time as _time
from collections import OrderedDict as _OrderedDict
_query_embed_cache = _OrderedDict()
_QUERY_EMBED_CACHE_MAX = int(os.environ.get("GUAARDVARK_QUERY_EMBED_CACHE_SIZE", "256"))
_QUERY_EMBED_CACHE_TTL = float(os.environ.get("GUAARDVARK_QUERY_EMBED_CACHE_TTL", "300"))


def _get_cached_query_embedding(query: str):
    """Return the query-side embedding for `query`, cached with TTL. Uses Settings.embed_model
    .get_query_embedding — same model and query-side semantics as the retriever, so the vector
    is in the index's space (important for asymmetric models). None on failure → the retriever
    embeds it itself."""
    try:
        from llama_index.core import Settings
        embed_model = getattr(Settings, "embed_model", None)
        if embed_model is None:
            return None
        from backend.config import get_active_embedding_model
        # The query prompt is part of the key: a re-index for the model's prompts
        # changes it, and a vector cached before would be in the old space.
        key = (get_active_embedding_model(), _client_prompts(embed_model)[0], query)
        now = _time.time()
        with _index_operation_lock:
            hit = _query_embed_cache.get(key)
            if hit is not None:
                vec, ts = hit
                if now - ts <= _QUERY_EMBED_CACHE_TTL:
                    _query_embed_cache.move_to_end(key)
                    return vec
                del _query_embed_cache[key]
        vec = embed_model.get_query_embedding(query)
        if not vec:
            return None
        with _index_operation_lock:
            _query_embed_cache[key] = (vec, now)
            _query_embed_cache.move_to_end(key)
            while len(_query_embed_cache) > _QUERY_EMBED_CACHE_MAX:
                _query_embed_cache.popitem(last=False)
        return vec
    except Exception as e:
        logger.debug(f"Query-embed cache skipped: {e}")
        return None


def _persist_dir_for(project_id=None) -> str:
    """Resolve the on-disk index directory for a project (mirrors get_or_create_index)."""
    from backend.config import INDEX_ROOT, PROJECT_INDEX_MODE
    index_mode = os.getenv("GUAARDVARK_PROJECT_INDEX_MODE", PROJECT_INDEX_MODE)
    index_root = os.getenv("GUAARDVARK_INDEX_ROOT", INDEX_ROOT)
    if index_mode == "per_project" and project_id:
        return contained_path(index_root, str(project_id))
    return index_root


_embed_dim_cache: Dict[str, int] = {}
_embed_sync_gave_up: Optional[str] = None


def _client_prompts(client) -> tuple:
    """(query, document) prompts an embedding client applies, None for none."""
    return tuple((getattr(client, attr, None) or None) for attr in ("query_instruction", "text_instruction"))


def _follow_recorded_prompts() -> None:
    """Rebuild the client when the index's prompt record no longer matches it.

    A re-index started in another process records new prompts while this one
    holds a loaded index, which search does not reload. Reads the record file
    only; the fuller check runs in get_or_create_index.
    """
    try:
        from llama_index.core import Settings as _LISettings
        from backend.services.embedding_prompts import recorded_prompts
        client = getattr(_LISettings, "embed_model", None)
        model = getattr(client, "model_name", None)
        recorded = recorded_prompts(model) if isinstance(model, str) else None
        if recorded is not None and _client_prompts(client) != tuple(recorded):
            _sync_embed_model()
    except Exception as e:
        logger.debug("Prompt record check skipped: %s", e)


def _sync_embed_model(model: Optional[str] = None) -> None:
    """Rebuild the embedding client when Settings chose a different model, or
    the index's recorded prompts no longer match the client's.

    A Celery worker keeps the client it built when it started. After a switch in
    Settings it would go on embedding with the old model into the old width's
    table while chat searched the new one; after a re-index for the model's
    prompts it would go on embedding passages without them. The web server swaps
    its own client in the switch route, so there a model change is a no-op.
    """
    global index, storage_context, _embed_sync_gave_up
    try:
        if model is None:
            from backend.config import get_active_embedding_model
            model = get_active_embedding_model()
        if not model or model == _embed_sync_gave_up:
            return
        from llama_index.core import Settings as _LISettings
        from backend.services.embedding_prompts import index_prompts
        current_client = getattr(_LISettings, "embed_model", None)
        current = getattr(current_client, "model_name", None)
        if current == model and _client_prompts(current_client) == tuple(index_prompts(model)):
            return
        from backend.utils.llm_service import get_default_embed_model
        client = get_default_embed_model()
        if getattr(client, "model_name", None) != model:
            _embed_sync_gave_up = model
            logger.warning(
                "Embedding client for %s came back as %s; keeping %s",
                model, getattr(client, "model_name", None), current,
            )
            return
        _LISettings.embed_model = client
        index = None
        storage_context = None
        try:
            from flask import current_app, has_app_context
            if has_app_context():
                current_app.config.pop("INDEX_CACHE", None)
                current_app.config["LLAMA_INDEX_EMBED_MODEL"] = client
        except Exception:
            pass
        logger.info(
            "Embedding model is %s with prompts %s (this process had %s with %s): "
            "client rebuilt, index handle reset",
            model, _client_prompts(client), current, _client_prompts(current_client),
        )
    except Exception as e:
        logger.warning("Could not bring the embedding client in line with %s: %s", model, e)


def _active_embed_dim() -> Optional[int]:
    """Embedding width of the active model, probed once per model and cached.

    pgvector bakes the dimension into the column type, so this has to be known
    before the table exists. Probing beats a hardcoded map: the operator can point
    the system at any Ollama embedding model.
    """
    override = os.environ.get("GUAARDVARK_EMBEDDING_DIM", "").strip()
    if override:
        try:
            return int(override)
        except ValueError:
            logger.warning("GUAARDVARK_EMBEDDING_DIM=%r is not an integer; ignoring", override)
    try:
        from backend.config import get_active_embedding_model
        model = get_active_embedding_model()
    except Exception:
        model = "unknown"
    if model in _embed_dim_cache:
        return _embed_dim_cache[model]
    # A box that has indexed before already holds the width: no model is loaded
    # for it (#599).
    stored = _stored_embed_dim(model) if model != "unknown" else None
    if stored:
        _embed_dim_cache[model] = stored
        logger.info("Embedding dimension for %s: %d (from its vector table)", model, stored)
        return stored
    # Probe the client that will actually embed, and only once it is the chosen model;
    # probing a stale client cached the old width under the new model's name.
    if model != "unknown":
        _sync_embed_model(model)
    # The worker builds the app inside its first task, often a GPU render: its
    # probe asks Ollama to unload the model again right away (#599).
    if model != "unknown" and os.environ.get("CELERY_WORKER_MODE", "false").lower() == "true":
        dim = _probe_embed_dim_unloading(model)
        if dim:
            _embed_dim_cache[model] = dim
            _remember_embed_dim(model, dim)
            logger.info("Embedding dimension for %s: %d (probed, model unloaded again)", model, dim)
            return dim
    try:
        from llama_index.core import Settings
        embed_model = getattr(Settings, "embed_model", None)
        if embed_model is None:
            return None
        dim = len(embed_model.get_query_embedding("dimension probe"))
        if getattr(embed_model, "model_name", model) == model:
            _embed_dim_cache[model] = dim
            _remember_embed_dim(model, dim)
        logger.info("Embedding dimension for %s: %d", model, dim)
        return dim
    except Exception as e:
        logger.warning("Could not probe embedding dimension: %s", e)
        return None


# embedding_meta.json key: the width last measured for a model, {"model", "dim"}.
EMBED_WIDTH_KEY = "embedding_width"


def _remember_embed_dim(model: str, dim: int) -> None:
    """Record ``dim`` as ``model``'s width beside the index's model record.

    A table's column type gives its width but not the model that wrote it: after
    a switch the old model's table is still there, at its own width, until a
    reset drops it. The record ties a width to a model, and the table confirms
    it (see _stored_embed_dim)."""
    try:
        from backend.services.embedding_prompts import read_meta, write_meta
        rec = read_meta().get(EMBED_WIDTH_KEY)
        if isinstance(rec, dict) and rec.get("model") == model and rec.get("dim") == dim:
            return
        write_meta({EMBED_WIDTH_KEY: {"model": model, "dim": int(dim)}})
    except Exception as e:
        logger.debug("Could not record the embedding width of %s: %s", model, e)


def _vector_table_widths() -> set:
    """Widths of this installation's pgvector tables, read from the column type
    (``atttypmod`` of ``embedding``: n for vector(n) and halfvec(n))."""
    mine = f"data_guaardvark_{_test_table_prefix()}"
    conn = _pg_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT c.relname, a.atttypmod FROM pg_class c "
                "JOIN pg_attribute a ON a.attrelid = c.oid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE c.relkind = 'r' AND n.nspname = current_schema() "
                "AND c.relname LIKE %s AND a.attname = 'embedding' AND NOT a.attisdropped",
                ("data_guaardvark%",),
            )
            return {int(w) for name, w in cur.fetchall()
                    if name.startswith(mine) and int(w) > 0
                    and (mine != "data_guaardvark_" or not name.startswith("data_guaardvark_test_"))}
    finally:
        conn.close()


def _stored_embed_dim(model: str) -> Optional[int]:
    """``model``'s width without loading it, or None when it has to be probed.

    The recorded width counts only for the model it was recorded for, and only
    while a vector table of that width exists. A different active model (a
    switch, whose route records the new width itself) or no table yet means a
    probe, so the reset path decides as before."""
    if _vector_backend() != "pgvector":
        return None
    try:
        from backend.services.embedding_prompts import read_meta
        rec = read_meta().get(EMBED_WIDTH_KEY)
        if not isinstance(rec, dict):
            return None
        dim = int(rec.get("dim") or 0)
        rec_model = rec.get("model")
        if dim <= 0 or not rec_model:
            return None
        if rec_model != model:
            from backend.utils.ollama_resource_manager import same_model
            if same_model(rec_model, model) is not True:
                return None
        return dim if dim in _vector_table_widths() else None
    except Exception as e:
        logger.debug("Stored embedding width unavailable: %s", e)
        return None


def _probe_embed_dim_unloading(model: str) -> Optional[int]:
    """Embed one string with ``keep_alive: 0``, so Ollama drops the model again
    right after; its width, or None when that request failed."""
    try:
        import requests
        from backend.utils.ollama_resource_manager import get_ollama_base_url
        resp = requests.post(
            f"{get_ollama_base_url()}/api/embed",
            json={"model": model, "input": "dimension probe", "keep_alive": 0},
            timeout=(10, 600),
        )
        resp.raise_for_status()
        vectors = (resp.json() or {}).get("embeddings") or []
        return len(vectors[0]) if vectors and vectors[0] else None
    except Exception as e:
        logger.info("Unloading width probe for %s failed (%s); probing through the client", model, e)
        return None


def _vector_backend() -> str:
    return os.environ.get("GUAARDVARK_VECTOR_STORE", "pgvector").lower()


def _test_table_prefix() -> str:
    """Scope prefix that keeps a test run out of the real vector tables.

    Tests give the ORM its own database, so `Document.id` restarts at 1 while the
    vector store still resolves `DATABASE_URL` from `backend.config` directly.
    `add_file_to_index` purges by document id before inserting, so a test
    indexing its first document deletes the real document 1's vectors. Scoping
    the table name is the one place that closes every such path at once.
    """
    if os.environ.get("GUAARDVARK_MODE") == "test":
        return "test_"
    if "PYTEST_CURRENT_TEST" in os.environ:
        return "test_"
    return ""


def _store_scope(project_id=None):
    """The project a document's vectors are stored under: its own in per_project
    mode, None (the shared table) otherwise. get_or_create_index writes every
    document to the shared table in global mode, so a purge keyed by the
    document's project there looked in a table that is never written, removed
    nothing, and re-indexing left the old copy beside the new one."""
    from backend.config import PROJECT_INDEX_MODE
    mode = os.getenv("GUAARDVARK_PROJECT_INDEX_MODE", PROJECT_INDEX_MODE)
    return project_id if mode == "per_project" else None


def _pg_table_name(project_id=None, profile: Optional[str] = None) -> Optional[str]:
    """Per (profile, scope, dimension) table.

    Putting the dimension in the name means switching embedding models lands in a
    different table instead of contaminating an existing one -- the failure the
    name-based dimension lock and _sanitize_vector_store_dimensions exist to paper
    over on the JSON store. The profile makes each projection its own table, so
    two profiles over the same corpus cannot read each other's vectors.

    The default profile resolves to the bare scope, so an installation that never
    touches profiles keeps the table name it already has.
    """
    dim = _active_embed_dim()
    if not dim:
        return None
    try:
        from backend.services.index_profiles import projection_key
        scope = projection_key(profile, project_id)
    except Exception:
        scope = str(project_id) if project_id else "global"
    scope = re.sub(r"[^A-Za-z0-9_]", "_", scope)[:60]
    return f"guaardvark_{_test_table_prefix()}{scope}_{dim}"


# Set when the configured vector store could not be built and an EMPTY in-memory
# store was substituted. Retrieval still answers in that state, which is the whole
# danger: every result looks normal while the real index is not being consulted.
# Read by search_with_llamaindex so the trace says so.
_vector_store_fallback_reason: Optional[str] = None
# Latch so the warning below is emitted once per process, not per query.
_fallback_warned = False
# True when the fallback came from an unreachable embedding backend, which
# clears by itself once Ollama answers; a store that failed to build does not.
_fallback_transient = False
_last_fallback_retry = 0.0
# How often a process on the stand-in store checks whether it can leave it.
_FALLBACK_RETRY_S = 30.0


def vector_store_fallback_reason() -> Optional[str]:
    """Why the configured vector store is not in use, or None when it is."""
    return _vector_store_fallback_reason


def _fall_back_to_simple(reason: str, transient: bool = False):
    global _vector_store_fallback_reason, _fallback_transient
    _vector_store_fallback_reason = reason
    _fallback_transient = transient
    logger.warning(
        "pgvector requested but %s — using an EMPTY SimpleVectorStore; "
        "the persisted index will NOT be consulted", reason,
    )
    return SimpleVectorStore() if SimpleVectorStore else None


def _lift_transient_fallback() -> bool:
    """Drop an index built on the stand-in store once the embedding backend answers.

    A backend or worker that starts while Ollama is down cannot learn the
    embedding width, so it builds on an empty in-memory store. That index is
    cached for the life of the process, which left search empty, and indexing
    writing nowhere, until a restart. Checked at most every _FALLBACK_RETRY_S;
    returns True when the cached index was dropped so the caller rebuilds it.
    """
    global index, storage_context, _last_fallback_retry
    if not (_vector_store_fallback_reason and _fallback_transient):
        return False
    now = time.monotonic()
    if now - _last_fallback_retry < _FALLBACK_RETRY_S:
        return False
    _last_fallback_retry = now
    if not _active_embed_dim():
        return False
    logger.warning(
        "Embedding backend reachable again; rebuilding the index on the configured "
        "vector store (was: %s)", _vector_store_fallback_reason,
    )
    with _index_operation_lock:
        index = None
        storage_context = None
        try:
            from flask import current_app
            current_app.config.get("INDEX_CACHE", {}).clear()
        except Exception:
            pass  # no app context (Celery worker): the module globals are the only cache
    return True


def _make_vector_store(project_id=None, profile: Optional[str] = None):
    """Build the configured vector store. Returns None to mean 'use the default'."""
    global _vector_store_fallback_reason
    backend = _vector_backend()
    if backend != "pgvector":
        _vector_store_fallback_reason = None
        return SimpleVectorStore() if SimpleVectorStore else None

    table = _pg_table_name(project_id, profile)
    dim = _active_embed_dim()
    if not table or not dim:
        return _fall_back_to_simple(
            "the embedding dimension is unknown (embedding backend unreachable? "
            "set GUAARDVARK_EMBEDDING_DIM to pin it)",
            transient=True,
        )

    try:
        store = _pgvector_store(table, dim)
        _vector_store_fallback_reason = None
        return store
    except Exception as e:
        return _fall_back_to_simple(
            f"it is unavailable ({e.__class__.__name__}: {str(e)[:180]})"
        )


def _database_url(driver: str):
    """config.DATABASE_URL as a SQLAlchemy URL for ``driver``.

    Read the way the app's own engine reads it: the password, host and port are
    optional, special characters are percent-encoded, and ``?`` options count.
    """
    from sqlalchemy.engine import make_url
    from backend.config import DATABASE_URL
    url = make_url(DATABASE_URL).set(drivername=f"postgresql+{driver}")
    if driver == "asyncpg":
        # asyncpg refuses libpq's option names; it takes sslmode's values as ``ssl``.
        options = {k: v for k, v in url.query.items() if k in ("host", "port")}
        if "sslmode" in url.query:
            options["ssl"] = url.query["sslmode"]
        url = url.set(query=options)
    return url


def _pgvector_store(table: str, dim: int):
    """A pgvector store over ``data_<table>``, its lookup indexes in place. Raises on failure."""
    store = _pgvector_store_class().from_params(
        # As text with the password in it: the library calls str() on a URL, which masks it.
        connection_string=_database_url("psycopg2").render_as_string(hide_password=False),
        async_connection_string=_database_url("asyncpg").render_as_string(hide_password=False),
        table_name=table,
        embed_dim=dim,
        hybrid_search=True,
        text_search_config="english",
        # pgvector's hnsw index rejects vector columns above 2000 dimensions.
        # halfvec (16-bit) raises the ceiling to 4000 and indexes fine at 2560.
        # The precision loss is immaterial for cosine ranking; being unindexed
        # is not -- it would mean a sequential scan of every row per query.
        use_halfvec=(dim > 2000),
        hnsw_kwargs={
            "hnsw_m": 16,
            "hnsw_ef_construction": 64,
            "hnsw_ef_search": 40,
            # halfvec columns need the halfvec opclass; the vector one is rejected.
            "hnsw_dist_method": "halfvec_cosine_ops" if dim > 2000 else "vector_cosine_ops",
        },
    )
    logger.info("Vector store: pgvector table data_%s (dim=%d)", table, dim)
    _ensure_document_id_index(table)
    _ensure_lookup_indexes(table)
    return store



def _ensure_document_id_index(table: str) -> None:
    """Index the document_id prefix that re-indexing deletes by.

    Re-indexing a document first removes its existing vectors, matching
    `metadata_->>'document_id' LIKE 'doc\\_<id>\\_%'`. PGVectorStore builds an
    HNSW index on the embedding and a GIN index on the text, but nothing on that
    expression, so the delete was a sequential scan of the whole table -- and
    because `metadata_` is large enough to be TOASTed, every row had to be
    detoasted to evaluate it. Measured at 55,844 rows: 591 ms per document, and
    growing linearly, so the cost of ingesting one document rose with the size of
    the corpus already ingested.

    `text_pattern_ops` is required: on a non-C collation the default operator
    class cannot serve a prefix LIKE. Created here so a fresh install gets it
    without a migration step; IF NOT EXISTS makes it idempotent.
    """
    from psycopg2 import sql as pgsql
    ddl = pgsql.SQL(
        "CREATE INDEX IF NOT EXISTS {} ON {} ((metadata_->>'document_id') text_pattern_ops)"
    ).format(pgsql.Identifier(f"{table}_docid_prefix"), pgsql.Identifier(f"data_{table}"))
    try:
        conn = _pg_connect()
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(ddl)
        finally:
            conn.close()
    except Exception as e:
        # Not fatal: without it re-indexing is slower, not wrong.
        if "does not exist" in str(e):
            logger.debug("data_%s is not created yet; its document_id index waits for the first document", table)
        else:
            logger.warning("Could not ensure document_id index on data_%s: %s", table, e)


# pgvector 0.8.0 added iterative index scans. Without one an HNSW scan stops after
# ef_search candidates and the filter runs on those, so a filtered search, or one
# asking for more rows than ef_search, comes back short. Measured on 476k rows,
# ef_search 40, content_type = 'table', LIMIT 20: 3 rows without it, 20 with it
# in 30 ms. relaxed_order may return rows slightly out of distance order; the
# reranker and the fusion step reorder them anyway.
HNSW_ITERATIVE_SCAN = "relaxed_order"

_pgvector_store_cls = None


def _set_iterative_scan(dbapi_connection, _record=None) -> None:
    """Turn iterative HNSW scans on for one new connection; a pgvector older
    than 0.8.0 rejects the setting and is left as it was."""
    try:
        cur = dbapi_connection.cursor()
        try:
            cur.execute(f"SET hnsw.iterative_scan = '{HNSW_ITERATIVE_SCAN}'")
        finally:
            cur.close()
        dbapi_connection.commit()
    except Exception as e:
        try:
            dbapi_connection.rollback()
        except Exception:
            pass
        logger.debug("hnsw.iterative_scan not set (%s)", str(e)[:120])


_FILTER_KEY_RE = re.compile(r"[A-Za-z0-9_.\-]+")


def _sql_safe_filter(filter_):
    """A copy of a metadata filter that is safe to place in SQL text.

    The library writes a filter's key and value straight into the statement
    between quotes. A value arrives from a tool parameter (the content type a
    model or an MCP client asks for), so a quote in it could close the string
    and add SQL of its own. Quotes are doubled, colons are escaped so they are
    not read as bind parameters, and a key that is not a plain name is refused.
    """
    key = str(filter_.key)
    if not _FILTER_KEY_RE.fullmatch(key):
        raise ValueError(f"Unsupported metadata filter key: {key!r}")

    def clean(value):
        if isinstance(value, str):
            return value.replace("'", "''").replace(":", "\\:")
        if isinstance(value, (list, tuple)):
            return [clean(v) for v in value]
        return value

    return filter_.model_copy(update={"value": clean(filter_.value)})


def _pgvector_store_class():
    """PGVectorStore whose connections use iterative HNSW scans."""
    global _pgvector_store_cls
    if _pgvector_store_cls is None:
        from llama_index.vector_stores.postgres import PGVectorStore as _LibraryStore
        from sqlalchemy import event

        # Keeps the library's class name: _needs_docstore_nodes and
        # unified_index_manager recognise the pgvector store by it, and under
        # any other name every chunk is mirrored into docstore.json again.
        class PGVectorStore(_LibraryStore):
            def _build_filter_clause(self, filter_):
                return super()._build_filter_clause(_sql_safe_filter(filter_))

            def _connect(self):
                fresh = self._engine is None
                super()._connect()
                if fresh:
                    event.listen(self._engine, "connect", _set_iterative_scan)
                    event.listen(self._async_engine.sync_engine, "connect", _set_iterative_scan)

        _pgvector_store_cls = PGVectorStore
    return _pgvector_store_cls


def _ensure_lookup_indexes(table: str) -> None:
    """Index what the retrieval and stats paths look rows up by.

    node_id: the keyword leg fetches stored vectors by node id; unindexed, each
    lookup was a sequential scan (292 ms at 476k rows). The partial index holds
    only corpus-summary rows, so counting them does not parse every row's
    metadata. Built CONCURRENTLY so indexing can go on meanwhile.
    """
    from psycopg2 import sql as pgsql
    tbl = pgsql.Identifier(f"data_{table}")
    ddls = {
        f"{table}_node_id": pgsql.SQL("CREATE INDEX CONCURRENTLY IF NOT EXISTS {} ON {} (node_id)"),
        # Finds a chunk by its exact text, for _reuse_stored_embeddings.
        f"{table}_text_md5": pgsql.SQL("CREATE INDEX CONCURRENTLY IF NOT EXISTS {} ON {} (md5(text))"),
        f"{table}_summaries": pgsql.SQL(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS {} ON {} ((1)) "
            "WHERE metadata_->>'content_type' = 'raptor_summary'"),
    }
    try:
        conn = _pg_connect()
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                for name, ddl in ddls.items():
                    # A concurrent build that was interrupted leaves an invalid
                    # index behind, which IF NOT EXISTS would then keep.
                    cur.execute(
                        "SELECT i.indisvalid FROM pg_class c JOIN pg_index i ON i.indexrelid = c.oid "
                        "WHERE c.relname = %s", (name,))
                    row = cur.fetchone()
                    if row is not None and not row[0]:
                        cur.execute(pgsql.SQL("DROP INDEX CONCURRENTLY IF EXISTS {}").format(pgsql.Identifier(name)))
                    if row is None or not row[0]:
                        cur.execute(ddl.format(pgsql.Identifier(name), tbl))
        finally:
            conn.close()
    except Exception as e:
        if "does not exist" in str(e):
            logger.debug("data_%s is not created yet; its lookup indexes wait for the first document", table)
        else:
            logger.warning("Could not ensure lookup indexes on data_%s: %s", table, e)


_tables_with_indexes: set = set()
_tables_with_indexes_lock = threading.Lock()


def _ensure_indexes_after_write(project_id=None, profile: Optional[str] = None) -> None:
    """The lookup indexes on a table that has just been written, once per process.

    The store is built before PGVectorStore creates its table on the first
    insert, so a table born in a running process (a new profile's projection, a
    fresh install's first document) had none of them until a restart built the
    store again. Without the document_id index the stats count walked the whole
    table once per document: 15,600 rows held the Settings page for minutes.
    """
    if _vector_backend() != "pgvector":
        return
    table = _pg_table_name(project_id, profile)
    if not table or table in _tables_with_indexes:
        return
    with _tables_with_indexes_lock:
        if table in _tables_with_indexes:
            return
        _ensure_document_id_index(table)
        _ensure_lookup_indexes(table)
        _tables_with_indexes.add(table)


def _pg_connect():
    import psycopg2
    url = _database_url("psycopg2")
    args, kwargs = url.get_dialect()().create_connect_args(url)
    return psycopg2.connect(*args, **kwargs)


class PurgeResult(int):
    """Rows removed by `purge_document_vectors`, and why when that is zero.

    Five conditions used to come back as a bare 0 -- no pgvector, no document id,
    no table, a failed DELETE, and a genuine "nothing to purge" -- and the callers
    that delete or re-index a document could not tell "already clean" from "the
    old copy is still there". This is an int so the callers that sum or
    truth-test the count keep working; `reason` is None when the DELETE ran (so a
    zero means nothing was there) and names the condition when it did not.
    """

    reason: Optional[str]

    def __new__(cls, removed: int = 0, reason: Optional[str] = None):
        obj = int.__new__(cls, removed)
        obj.reason = reason
        return obj

    @property
    def ok(self) -> bool:
        """Whether the purge actually ran, whatever it removed."""
        return self.reason is None

    def __repr__(self) -> str:
        return f"PurgeResult({int(self)}, reason={self.reason!r})"


def vector_row_watermark(project_id=None, profile: Optional[str] = None) -> Optional[int]:
    """The highest row id in the scope's vector table (0 when it is empty), or
    None when that cannot be read (not pgvector, no table, an error). Rows above
    it were inserted afterwards; purge_document_vectors(up_to_row=...) leaves them."""
    if _vector_backend() != "pgvector":
        return None
    table = _pg_table_name(_store_scope(project_id), profile)
    if not table:
        return None
    try:
        conn = _pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(f'SELECT COALESCE(MAX(id), 0) FROM "data_{table}"')
                row = cur.fetchone()
        finally:
            conn.close()
        return int(row[0]) if row else 0
    except Exception as e:
        logger.warning("Could not read the vector table watermark: %s", e)
        return None


def purge_document_vectors(document_id, project_id=None, profile: Optional[str] = None,
                           up_to_row: Optional[int] = None) -> PurgeResult:
    """Remove a document's existing vectors before re-indexing it.

    Returns a `PurgeResult`: the rows removed, with `reason` set when no DELETE
    ran (`not_pgvector`, `no_document_id`, `no_table`, or `error: ...`). A plain
    zero with no reason means the table was checked and held nothing for this id.

    The JSON store kept embeddings in a dict keyed by node id, so re-indexing a file
    overwrote its nodes in place. pgvector does not: `add()` INSERTs, so every
    re-index appended a second full copy of the document. Measured before this
    existed: 74,451 rows for 30,945 distinct nodes -- 58% of the index was
    duplicates, one chunk stored 135 times -- which inflates storage, slows every
    query, and lets one passage occupy several of the caller's result slots.

    Deletes by the `document_id` metadata stamped on every node at ingest, which
    covers all of a file's parsed documents at once (a PDF contributes one per page).

    ``up_to_row`` limits it to rows with an id up to that one (vector_row_watermark
    read before a re-index inserted), so the copy just inserted stays.
    """
    if _vector_backend() != "pgvector":
        return PurgeResult(0, "not_pgvector")
    if document_id is None:
        return PurgeResult(0, "no_document_id")
    table = _pg_table_name(_store_scope(project_id), profile)
    if not table:
        return PurgeResult(0, "no_table")
    # The stored key is the LlamaIndex document id, `doc_<db_id>_<content_hash>` --
    # NOT the bare database id. One file yields several of them (a PDF contributes
    # one per page), and the hash changes whenever the file's content changes, which
    # is exactly when a re-index happens. So match the `doc_<db_id>_` prefix rather
    # than an exact id, or a re-index of edited content leaves the old copy behind.
    #
    # The underscores must be escaped: `_` is a LIKE wildcard, so an unescaped
    # `doc_2216_%` would also match `doc_22160_...` and delete another document's
    # vectors.
    pattern = "doc\\_{}\\_%".format(str(document_id).replace("\\", "\\\\"))
    try:
        conn = _pg_connect()
        try:
            with conn.cursor() as cur:
                if up_to_row is None:
                    cur.execute(
                        f'DELETE FROM "data_{table}" '
                        f'WHERE metadata_->>\'document_id\' LIKE %s ESCAPE \'\\\'',
                        (pattern,),
                    )
                else:
                    cur.execute(
                        f'DELETE FROM "data_{table}" '
                        f'WHERE metadata_->>\'document_id\' LIKE %s ESCAPE \'\\\' AND id <= %s',
                        (pattern, int(up_to_row)),
                    )
                removed = cur.rowcount or 0
            conn.commit()
        finally:
            conn.close()
        if removed:
            logger.info("Re-index: removed %d existing vector(s) for document %s",
                        removed, document_id)
    except Exception as e:
        logger.warning("Could not purge existing vectors for document %s: %s", document_id, e)
        return PurgeResult(0, f"error: {e.__class__.__name__}: {str(e)[:200]}")
    # A purge of the whole document (not the bounded one a re-index runs) is a
    # delete: it leaves every projection, so no profile answers from a file
    # that is gone.
    if profile is None and up_to_row is None:
        _purge_from_profile_tables(document_id, project_id)
    return PurgeResult(removed)


def _purge_from_profile_tables(document_id, project_id=None) -> None:
    try:
        from backend.services.index_profiles import BASE_PROFILE, load_profiles
        names = [p.name for p in load_profiles() if p.name != BASE_PROFILE]
    except Exception:
        return
    scope = _store_scope(project_id)
    for name in names:
        try:
            # A profile that was never built has no table; there is nothing to delete.
            found = locate_vector_table(scope, name)
            if found.table:
                purge_document_vectors(document_id, project_id, profile=name)
            elif found.reason in ("lookup_failed", "embedding_unreachable"):
                logger.warning("Could not purge document %s from profile %s: %s", document_id, name, found.detail)
        except Exception as e:  # noqa: BLE001 - the base purge already ran
            logger.warning("Could not purge document %s from profile %s: %s", document_id, name, e)


# --- Profile projections ------------------------------------------------------
#
# Each profile other than the base has its own table, cut with its own chunk
# size and embedded with the same model and prompt as the base. They are written
# here: by every ingest while a profile is on (update_profile_projections) and by
# a profile's build job (backend/tasks/index_profile_tasks.py).

class ProfileUnavailable(RuntimeError):
    """A profile's table cannot be used here; the message says why."""


_profile_indexes: Dict[str, Any] = {}
_profile_chunkers: Dict[int, Any] = {}
_profile_lock = threading.Lock()


def profile_chunk_tokens(chunk_chars: int) -> int:
    """Top-tier token size that cuts prose into passages of about ``chunk_chars``.

    The standard chunker's 1000-token top tier yields hierarchical leaves that
    average BASE_CHUNK_CHARS characters (measured), so the tier scales with the
    ratio.
    """
    from backend.services.index_profiles import BASE_CHUNK_CHARS
    return max(200, int(round(int(chunk_chars) * 1000 / BASE_CHUNK_CHARS)))


def _profile_chunker(chunk_chars: int):
    from backend.utils.enhanced_rag_chunking import ChunkingStrategy, EnhancedRAGChunker
    tokens = profile_chunk_tokens(chunk_chars)
    with _profile_lock:
        chunker = _profile_chunkers.get(tokens)
        if chunker is None:
            chunker = EnhancedRAGChunker(default_strategy=ChunkingStrategy(
                name=f"profile_{chunk_chars}",
                max_chunk_size=tokens,
                overlap_size=max(20, tokens // 5),
                use_semantic_splitting=True,
                use_hierarchical_splitting=True,
            ))
            _profile_chunkers[tokens] = chunker
    return chunker


def profile_index(profile: str, project_id=None):
    """A VectorStoreIndex over ``profile``'s own table. Raises ProfileUnavailable."""
    if _vector_backend() != "pgvector":
        raise ProfileUnavailable("index profiles need the pgvector store")
    _lazy_load_llamaindex()
    _sync_embed_model()
    from backend.config import get_active_embedding_model
    table = _pg_table_name(_store_scope(project_id), profile)
    dim = _active_embed_dim()
    if not table or not dim:
        raise ProfileUnavailable("the embedding model's dimension is unknown")
    key = f"{table}|{get_active_embedding_model()}"
    with _profile_lock:
        idx = _profile_indexes.get(key)
    if idx is None:
        try:
            store = _pgvector_store(table, dim)
        except Exception as e:
            raise ProfileUnavailable(f"its table could not be opened ({e.__class__.__name__}: {str(e)[:160]})")
        idx = VectorStoreIndex.from_vector_store(store)
        with _profile_lock:
            idx = _profile_indexes.setdefault(key, idx)
    return idx


# The embedding model reads at most 2,048 tokens of one passage. Dense JSON
# measured at about 1.4 characters a token (a 4,000-character passage reached
# 2,843 tokens, 2026-12-08), and every over-long input made Ollama reload the
# embedder on a full card while chat waited. 2,400 characters of embed text
# (metadata included) stays inside the window whatever the text is.
PROFILE_EMBED_MAX_CHARS = 2400


def _fit_embedding_window(nodes: list, max_chars: int = PROFILE_EMBED_MAX_CHARS) -> list:
    """Split every passage whose embed text (metadata included) is over ``max_chars``,
    source code too; each piece keeps the passage's metadata and contextual prefix."""
    from llama_index.core.schema import MetadataMode, TextNode
    from backend.utils.enhanced_rag_chunking import split_to_cap
    out = []
    for node in nodes:
        try:
            embed_text = node.get_content(metadata_mode=MetadataMode.EMBED)
        except Exception:
            out.append(node)
            continue
        if len(embed_text) <= max_chars:
            out.append(node)
            continue
        text = node.get_content()
        meta = getattr(node, "metadata", None) or {}
        raw = meta.get("original_text")
        prefix = text[:len(text) - len(raw)] if isinstance(raw, str) and raw and text.endswith(raw) else ""
        body = raw if prefix else text
        room = max(400, max_chars - (len(embed_text) - len(text)) - len(prefix))
        base = getattr(node, "ref_doc_id", None) or getattr(node, "node_id", "node")
        for piece in split_to_cap(body, room):
            if not piece.strip():
                continue
            piece_meta = dict(meta)
            if "original_text" in piece_meta:
                piece_meta["original_text"] = piece
            out.append(TextNode(
                text=prefix + piece,
                id_=f"{base}_{hashlib.md5(piece.encode('utf-8', 'replace')).hexdigest()[:8]}",
                metadata=piece_meta,
                relationships=dict(getattr(node, "relationships", {}) or {}),
                excluded_embed_metadata_keys=list(getattr(node, "excluded_embed_metadata_keys", []) or []),
                excluded_llm_metadata_keys=list(getattr(node, "excluded_llm_metadata_keys", []) or []),
            ))
    return out


def _dedupe_node_ids(nodes: list) -> list:
    seen, out = set(), []
    for n in nodes:
        nid = getattr(n, "node_id", None)
        if nid is not None and nid in seen:
            continue
        if nid is not None:
            seen.add(nid)
        out.append(n)
    return out


def index_document_into_profile(profile, documents: list, db_document, code_nodes: Optional[list] = None) -> int:
    """Write one document into ``profile``'s table, replacing its previous rows.

    ``documents`` are the parsed documents carrying the ingest metadata. Code
    files pass ``code_nodes``, the AST chunks the base index got: a profile
    changes how prose is cut, not how source is, and those nodes already carry
    their vectors. Returns the rows written; raises on failure.
    """
    import copy
    project_id = getattr(db_document, "project_id", None)
    idx = profile_index(profile.name, project_id)
    if code_nodes is not None:
        nodes = [copy.deepcopy(n) for n in code_nodes]
    else:
        errors: List[str] = []
        nodes = _profile_chunker(profile.chunk_chars).chunk_documents(
            documents, strategy_name="auto", errors=errors)
        if errors:
            raise RuntimeError(f"chunking failed: {errors[0]}")
        try:
            from backend.utils.contextual_prepender import prepend_context_to_document_nodes
            prepend_context_to_document_nodes(nodes)
        except Exception as e:  # noqa: BLE001 - same as the base ingest
            logger.warning("Document context prepending skipped for profile %s: %s", profile.name, e)
    nodes = _dedupe_node_ids(_fit_embedding_window(_split_oversized_nodes(nodes)))
    if not nodes:
        return 0
    before = vector_row_watermark(project_id, profile.name)
    if before is None:
        purge_document_vectors(getattr(db_document, "id", None), project_id, profile=profile.name)
    # Passages whose text the base index already embedded keep that vector.
    _reuse_stored_embeddings(nodes, project_id)
    idx.insert_nodes(nodes)
    _ensure_indexes_after_write(project_id, profile.name)
    if before is not None:
        purge_document_vectors(getattr(db_document, "id", None), project_id,
                               profile=profile.name, up_to_row=before)
    return len(nodes)


def _reads_as_text(value: str) -> bool:
    """True when ``value`` is text rather than a binary file decoded as text."""
    if not value or not value.strip():
        return False
    sample = value[:20000]
    if sample.lstrip().startswith(("%PDF", "PK\x03\x04", "\x89PNG", "GIF8")):
        return False
    bad = sum(1 for ch in sample if ch == "\ufffd" or (ord(ch) < 32 and ch not in "\n\r\t\f"))
    return bad / len(sample) < 0.01


def _join_passages(texts: List[str]) -> str:
    """Consecutive passages joined into one text, the overlap between neighbours kept once."""
    out = ""
    for text in texts:
        if not out:
            out = text
            continue
        overlap = 0
        for k in range(min(len(out), len(text), 800), 19, -1):
            if out.endswith(text[:k]):
                overlap = k
                break
        out = out + ("" if overlap else "\n\n") + text[overlap:]
    return out


def _documents_from_base_passages(db_document) -> list:
    """A document's text, part by part (a page, for a PDF), rebuilt from its base passages."""
    project_id = getattr(db_document, "project_id", None)
    table = resolve_existing_vector_table(_store_scope(project_id), None)
    if not table:
        return []
    pattern = "doc\\_{}\\_%".format(int(db_document.id))
    conn = _pg_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT COALESCE(metadata_->>'original_text', text), metadata_->>'doc_id', "
                f"metadata_->>'page_label', metadata_->>'heading_path' "
                f'FROM "data_{table}" WHERE metadata_->>\'document_id\' LIKE %s ESCAPE \'\\\' ORDER BY id',
                (pattern,),
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    parts: Dict[str, Dict[str, Any]] = {}
    for text, part, page, heading in rows:
        if not text:
            continue
        entry = parts.setdefault(part or "", {"texts": [], "page": page, "heading": heading})
        entry["texts"].append(text)
    documents = []
    for entry in parts.values():
        metadata = {"parsed_by": "base_index_passages"}
        if entry["page"]:
            metadata["page_label"] = entry["page"]
        documents.append(LlamaDocument(text=_join_passages(entry["texts"]), metadata=metadata))
    return documents


def build_document_into_profile(profile, db_document) -> Tuple[int, Optional[str]]:
    """One step of a profile build: read a registered document the way ingest
    does and write it into ``profile``. Returns (rows written, why it was skipped).

    The file is read through the same loader as ingest. A file that is gone is
    rebuilt from the text the registry kept for it, when it kept any.
    """
    from backend.config import UPLOAD_DIR
    from backend.utils.code_chunker import CodeAwareChunker
    _lazy_load_llamaindex()
    rel = getattr(db_document, "path", None) or ""
    file_path = rel if os.path.isabs(rel) else os.path.join(UPLOAD_DIR, rel)
    if rel and reads_on_demand(file_path):
        return 0, "read on demand, not indexed"
    documents = None
    if rel and os.path.exists(file_path):
        documents = get_documents_from_file(
            file_path=file_path,
            client=db_document.project.client_ref.name if db_document.project and db_document.project.client_ref else None,
            upload_date=db_document.uploaded_at.isoformat() if db_document.uploaded_at else None,
        )
        documents = [d for d in (documents or []) if not is_placeholder_document(d)
                     and (d.text or "").strip()]
    if not documents:
        # The file is gone or unreadable now. The registry's stored copy is used
        # only when it is text: for a PDF it can be the file's bytes decoded as
        # text, which would index as noise. Otherwise the document is cut again
        # from the passages the base index holds for it.
        stored = getattr(db_document, "content", None) or ""
        if _reads_as_text(stored):
            documents = [LlamaDocument(text=stored)]
        else:
            documents = _documents_from_base_passages(db_document)
    if not documents:
        return 0, "file not found and no stored text" if not os.path.exists(file_path) else "no text"
    stamp_document_metadata(documents, db_document, file_path)
    language = CodeAwareChunker().get_language(db_document.filename)
    code_nodes = None
    if language:
        code_nodes, _symbols, _imports = code_chunk_nodes(documents, db_document, file_path, language)
        code_nodes = _split_oversized_nodes(code_nodes)
    return index_document_into_profile(profile, documents, db_document, code_nodes), None


def _copy_text_record_to_profiles(nodes: list, project_id=None, identity: Optional[Dict[str, Any]] = None) -> None:
    """A record indexed from text (an entity summary, a repository analysis) is
    one passage whatever a profile's chunk size; profiles on and building or
    built get the same nodes, vectors included."""
    import copy
    try:
        from backend.services.index_profiles import write_targets
        targets = write_targets()
    except Exception:
        return
    for profile in targets:
        try:
            if identity:
                purge_nodes_by_metadata(identity, profile=profile.name, project_id=project_id)
            profile_index(profile.name, project_id).insert_nodes([copy.deepcopy(n) for n in nodes])
            _ensure_indexes_after_write(project_id, profile.name)
        except Exception as e:  # noqa: BLE001 - the base copy stands
            logger.warning("Profile %s: text record not copied: %s", profile.name, e)


def copy_text_records_into_profile(profile: str, project_id=None) -> int:
    """Copy the base table's text records (rows of no registry document) into a
    profile's table, vectors included. Run when a build finishes."""
    base = resolve_existing_vector_table(_store_scope(project_id), None)
    target = resolve_existing_vector_table(_store_scope(project_id), profile)
    if not base or not target:
        return 0
    conn = _pg_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f'INSERT INTO "data_{target}" (text, metadata_, node_id, embedding) '
                f'SELECT text, metadata_, node_id, embedding FROM "data_{base}" '
                f"WHERE COALESCE(metadata_->>'document_id', '') NOT LIKE 'doc\\_%%' ESCAPE '\\'"
            )
            copied = cur.rowcount or 0
        conn.commit()
    finally:
        conn.close()
    return copied


def update_profile_projections(documents: list, db_document, code_nodes: Optional[list] = None) -> None:
    """After a base ingest: write the document into every profile that is on and
    building or built. A failure is counted on that profile's build record and
    never fails the base ingest."""
    try:
        from backend.services.index_profiles import update_build, write_targets
        targets = write_targets()
    except Exception as e:
        logger.debug("profile projections skipped: %s", e)
        return
    for profile in targets:
        try:
            n = index_document_into_profile(profile, documents, db_document, code_nodes)
            logger.info("Profile %s: %d passage(s) for %s", profile.name, n,
                        getattr(db_document, "filename", "?"))
        except Exception as e:  # noqa: BLE001
            logger.warning("Profile %s: could not index document %s: %s",
                           profile.name, getattr(db_document, "id", None), e)
            try:
                update_build(profile.name, last_error=f"{getattr(db_document, 'filename', '')}: {e}"[:300])
            except Exception:
                pass


def retag_document_vectors(document_ids, project_id) -> int:
    """Stamp ``project_id`` (None removes it) on the vectors of already-indexed
    documents, as when their folder is linked to a project, so the project's chats
    retrieve them. Shared-table mode only: in per_project mode the vectors live in
    another table and the documents need a reindex. Returns the rows updated."""
    if _vector_backend() != "pgvector" or not document_ids:
        return 0
    if _store_scope(-1) is not None:
        logger.info("Vectors not re-tagged: per_project index mode keeps them in each project's table")
        return 0
    table = _pg_table_name(None)
    if not table:
        return 0
    patterns = ["doc\\_{}\\_%".format(int(d)) for d in document_ids]
    pid = None if project_id in (None, "") else str(project_id)
    # Every projection carries the tag, so a project's chat finds these
    # documents whichever profile it reads.
    tables = [table]
    try:
        from backend.services.index_profiles import BASE_PROFILE, load_profiles
        for p in load_profiles():
            if p.name != BASE_PROFILE:
                extra = resolve_existing_vector_table(None, p.name)
                if extra:
                    tables.append(extra)
    except Exception as e:  # noqa: BLE001
        logger.debug("profile tables not re-tagged: %s", e)
    try:
        conn = _pg_connect()
        try:
            updated = 0
            with conn.cursor() as cur:
                for i, name in enumerate(tables):
                    cur.execute(
                        f'UPDATE "data_{name}" SET metadata_ = (CASE WHEN %(pid)s::text IS NULL '
                        f"THEN metadata_::jsonb - 'project_id' "
                        f"ELSE jsonb_set(metadata_::jsonb, '{{project_id}}', to_jsonb(%(pid)s::text)) END)::json "
                        f"WHERE metadata_->>'document_id' LIKE ANY(%(patterns)s)",
                        {"pid": pid, "patterns": patterns},
                    )
                    if i == 0:
                        updated = cur.rowcount or 0
            conn.commit()
        finally:
            conn.close()
        if updated:
            logger.info("Re-tagged %d vector(s) of %d document(s) with project %s",
                        updated, len(document_ids), pid)
        return updated
    except Exception as e:  # noqa: BLE001 - the link itself stands
        logger.warning("Could not re-tag vectors for %d document(s): %s", len(document_ids), e)
        return 0


def resolve_existing_vector_table(project_id=None, profile: Optional[str] = None) -> Optional[str]:
    """Name of the vector table for a scope, WITHOUT needing an embedding model.

    `_pg_table_name` derives the name from the active model's dimension, which
    means probing the model. That is fine inside the app, but the MCP server runs
    as a bare subprocess with no Flask context and no initialised index, so the
    probe returns None and every read-only knowledge tool fails on an interface
    built specifically for MCP.

    The dimension is already encoded in the table name, so an existing table can
    simply be looked up. Falls back to the derived name when nothing is found, so
    a first-run caller still gets the table it is about to create.

    This returns a name, not a finding: the derived name is not checked to
    exist, and with the probe unavailable and several tables present it is the
    first by name. A caller that reports what it read to a person should use
    `locate_vector_table`, which says which of those conditions it met.
    """
    try:
        derived = _pg_table_name(project_id, profile)
    except Exception:
        derived = None
    if derived:
        return derived
    if _vector_backend() != "pgvector":
        return None

    try:
        rows = _vector_table_names(_vector_scope(project_id, profile))
    except Exception as e:
        logger.debug("vector table discovery failed: %s", e)
        return None

    if not rows:
        return None
    # Strip the "data_" prefix the store adds, to match _pg_table_name's contract.
    return rows[0][len("data_"):] if rows[0].startswith("data_") else rows[0]


def _vector_scope(project_id=None, profile: Optional[str] = None) -> str:
    """The scope part of a vector table's name, as `_pg_table_name` spells it."""
    try:
        from backend.services.index_profiles import projection_key
        scope = projection_key(profile, project_id)
    except Exception:
        scope = str(project_id) if project_id else "global"
    return re.sub(r"[^A-Za-z0-9_]", "_", scope)[:60]


def _vector_table_names(scope: str) -> List[str]:
    """Names of the tables whose name starts with a scope's prefix, sorted.
    Raises when the database cannot be asked."""
    conn = _pg_connect()
    try:
        with conn.cursor() as cur:
            # Escaped: `_` is a LIKE wildcard and the scope contains them.
            cur.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema='public' AND table_name LIKE %s ESCAPE '\\' "
                "ORDER BY table_name",
                ("data\\_guaardvark\\_" + scope.replace("_", "\\_") + "\\_%",),
            )
            return [r[0] for r in cur.fetchall()]
    finally:
        conn.close()


class VectorTable(NamedTuple):
    """Where a scope's vectors are, or why that cannot be said."""
    # Table name without the "data_" prefix; None when there is nothing to read.
    table: Optional[str]
    # None with a table, otherwise one of: not_pgvector, lookup_failed,
    # no_index, no_index_for_model, embedding_unreachable.
    reason: Optional[str] = None
    # The condition in a sentence a person can act on.
    detail: str = ""


def locate_vector_table(project_id=None, profile: Optional[str] = None) -> VectorTable:
    """The table that holds a scope's vectors, only if it exists and is the
    current one; otherwise the reason it cannot be named.

    A model change lands in a new table and leaves the old one behind, so a box
    can hold several tables for one scope, and only the active model's width
    says which is current. When that width cannot be probed (Ollama not
    started) a single table is still unambiguous; several are not, and picking
    one would read an index search does not use.
    """
    if _vector_backend() != "pgvector":
        return VectorTable(None, "not_pgvector", "The vector store is not pgvector.")

    scope = _test_table_prefix() + _vector_scope(project_id, profile)
    try:
        names = _vector_table_names(scope)
    except Exception as e:
        return VectorTable(None, "lookup_failed",
                           f"The database could not be asked which knowledge indexes exist: {str(e)[:160]}")
    # {dimension: name without "data_"}; a longer scope sharing this prefix is not ours.
    existing: Dict[int, str] = {}
    for name in names:
        m = re.fullmatch(rf"data_(guaardvark_{re.escape(scope)}_(\d+))", name)
        if m:
            existing[int(m.group(2))] = m.group(1)
    widths = ", ".join(str(d) for d in sorted(existing))

    try:
        derived = _pg_table_name(project_id, profile)
    except Exception:
        derived = None
    if derived:
        if derived in existing.values():
            return VectorTable(derived)
        try:
            from backend.config import get_active_embedding_model
            model = get_active_embedding_model()
        except Exception:
            model = "unknown"
        detail = (f"No knowledge index exists yet for the active embedding model "
                  f"({model}, {derived.rsplit('_', 1)[-1]} dimensions). Index documents with it first.")
        if existing:
            detail += (f" What exists was built with a different embedding model ({widths} "
                       "dimensions) and is not read, because search does not use it.")
        return VectorTable(None, "no_index_for_model", detail)

    if not existing:
        return VectorTable(None, "no_index", "No knowledge index found. Index some documents first.")
    if len(existing) == 1:
        return VectorTable(next(iter(existing.values())))
    return VectorTable(
        None, "embedding_unreachable",
        f"The embedding model could not be reached, and {len(existing)} knowledge indexes exist "
        f"({widths} dimensions), so the current one cannot be identified. Check that Ollama is "
        "running (Guaardvark starts it) and try again, or pin the width with GUAARDVARK_EMBEDDING_DIM.",
    )


def drop_vector_store(project_id=None, profile: Optional[str] = None) -> Dict[str, Any]:
    """Drop the backing vector table for a scope.

    Resetting the index used to mean deleting JSON files. With the vectors in
    Postgres that would leave every embedding orphaned while the index looked
    empty, so the reset path has to reach the database too.
    """
    if _vector_backend() != "pgvector":
        return {"backend": "simple", "dropped": False}
    table = _pg_table_name(project_id, profile)
    if not table:
        return {"backend": "pgvector", "dropped": False, "error": "dimension unknown"}
    full = f"data_{table}"
    try:
        conn = _pg_connect()
        try:
            from psycopg2 import sql as pgsql
            with conn.cursor() as cur:
                cur.execute(pgsql.SQL("DROP TABLE IF EXISTS {}").format(pgsql.Identifier(full)))
            conn.commit()
        finally:
            conn.close()
        logger.info("Dropped vector table %s", full)
        return {"backend": "pgvector", "dropped": True, "table": full}
    except Exception as e:
        logger.error("Failed dropping vector table %s: %s", full, e)
        return {"backend": "pgvector", "dropped": False, "table": full, "error": str(e)[:200]}



def drop_all_vector_stores(keep_width: Optional[int] = None) -> Dict[str, Any]:
    """Drop every vector table this installation owns, whatever its scope or dimension.

    Tables of ``keep_width`` are left for the caller, which empties them instead
    (see :func:`empty_vector_tables`).

    `drop_vector_store` derives one table name from the *active* embedding
    dimension, which is the wrong tool for a reset. Changing the embedding model
    is the main reason to reset at all, and after that change the derived name
    points at the NEW table -- so the old vectors, in the old dimension, would be
    left behind untouched while the UI reported the index cleared. Same for any
    per-project or per-profile table the scope in hand does not name.

    Matches on the storage layer's own prefix rather than a guessed list, so a
    table created by a scope this process has never seen is still removed.
    """
    if _vector_backend() != "pgvector":
        return {"backend": "simple", "dropped": []}
    dropped, failed = [], []
    try:
        conn = _pg_connect()
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = current_schema() AND tablename LIKE %s",
                    ("data_guaardvark%",),
                )
                tables = [r[0] for r in cur.fetchall()
                          if not (keep_width and r[0].endswith(f"_{int(keep_width)}"))]
                for t in tables:
                    try:
                        cur.execute(f'DROP TABLE IF EXISTS "{t}" CASCADE')
                        dropped.append(t)
                    except Exception as e:  # noqa: BLE001
                        failed.append({"table": t, "error": str(e)[:160]})
        finally:
            conn.close()
    except Exception as e:
        logger.error("Could not enumerate vector tables to drop: %s", e)
        return {"backend": "pgvector", "dropped": dropped, "error": str(e)[:200]}
    logger.info("Dropped %d vector table(s): %s", len(dropped), ", ".join(dropped) or "none")
    return {"backend": "pgvector", "dropped": dropped, "failed": failed}


# Rows that come from no Document and so are not rebuilt by re-indexing the
# documents, by content_type, with how each is rebuilt.
NOT_REBUILT_HOW = {
    "raptor_summary": "Corpus summaries: build them again (POST /api/index/build-corpus-summaries).",
    "repository_summary": "Repository summaries: index the repository's folder again "
                          "(POST /api/index/bulk with its folder id).",
    "repository_map": "Repository maps: index the repository's folder again "
                      "(POST /api/index/bulk with its folder id).",
}
NOT_REBUILT_OTHER = ("Other indexed text with no document behind it (entities, relationships, "
                     "metadata): POST /api/entity-indexing/index-all rebuilds entity and "
                     "relationship text; the rest returns when its source indexes it again.")


def rows_not_rebuilt(dim) -> List[Dict[str, Any]]:
    """What emptying the vector tables of one width loses that re-indexing the
    documents does not bring back: rows whose document_id is not a
    ``doc_<id>_`` source, counted by content_type, each with how to rebuild it.
    Empty when there are none or the tables cannot be read."""
    if _vector_backend() != "pgvector" or not dim:
        return []
    counts: Dict[str, int] = {}
    try:
        conn = _pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = current_schema() AND tablename LIKE %s",
                    ("data_guaardvark%",),
                )
                tables = [r[0] for r in cur.fetchall() if r[0].endswith(f"_{int(dim)}")]
                for t in tables:
                    cur.execute(
                        f"SELECT COALESCE(metadata_->>'content_type', ''), count(*) FROM \"{t}\" "
                        "WHERE COALESCE(metadata_->>'document_id', '') !~ '^doc_[0-9]+_' "
                        "GROUP BY 1"
                    )
                    for kind, n in cur.fetchall():
                        counts[kind] = counts.get(kind, 0) + int(n)
        finally:
            conn.close()
    except Exception as e:
        logger.warning("Could not count rows a rebuild will not restore: %s", e)
        return []
    out = []
    other = 0
    for kind, n in sorted(counts.items()):
        if kind in NOT_REBUILT_HOW:
            out.append({"kind": kind, "rows": n, "how": NOT_REBUILT_HOW[kind]})
        else:
            other += n
    if other:
        out.append({"kind": "other", "rows": other, "how": NOT_REBUILT_OTHER})
    return out


def empty_vector_tables(dim: int) -> Dict[str, Any]:
    """Empty every vector table of one width, keeping the tables.

    A new embedding model of the same width reads and writes the same tables as
    the one before it, and its vectors are not comparable with the old ones, so
    the old rows have to go. Emptied rather than dropped: a Celery worker that
    already set its store up on a table goes on inserting into it.
    """
    if _vector_backend() != "pgvector":
        return {"backend": "simple", "emptied": []}
    emptied, failed = [], []
    try:
        conn = _pg_connect()
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = current_schema() AND tablename LIKE %s",
                    ("data_guaardvark%",),
                )
                tables = [r[0] for r in cur.fetchall() if r[0].endswith(f"_{int(dim)}")]
                for t in tables:
                    try:
                        cur.execute(f'TRUNCATE TABLE "{t}"')
                        emptied.append(t)
                    except Exception as e:  # noqa: BLE001
                        failed.append({"table": t, "error": str(e)[:160]})
        finally:
            conn.close()
    except Exception as e:
        logger.error("Could not enumerate vector tables to empty: %s", e)
        return {"backend": "pgvector", "emptied": emptied, "error": str(e)[:200]}
    logger.info("Emptied %d vector table(s): %s", len(emptied), ", ".join(emptied) or "none")
    return {"backend": "pgvector", "emptied": emptied, "failed": failed}



def find_orphaned_vectors(project_id=None, profile: Optional[str] = None,
                          delete: bool = False) -> Dict[str, Any]:
    """Vectors whose owning Document row is gone. Counts, or removes when asked.

    Only file-derived nodes are candidates. Their ids are `doc_<document_id>_<hash>`,
    so a row is an orphan when that embedded id no longer exists in `documents`.

    Everything else is deliberately out of scope, because plenty of legitimate
    content has no Document row at all: RAPTOR summaries, entity and repository
    summaries, client and project metadata. An anti-join against `documents`
    would call all of it orphaned and delete it, which is a far worse outcome
    than leaving a stale vector behind.
    """
    table = resolve_existing_vector_table(project_id, profile)
    if not table or _vector_backend() != "pgvector":
        return {"backend": _vector_backend(), "orphans": 0, "removed": 0}

    # Candidates only: the id must actually be shaped `doc_<digits>_...`.
    where = (
        "metadata_->>'document_id' ~ '^doc_[0-9]+_' "
        "AND NOT EXISTS (SELECT 1 FROM documents d "
        "                WHERE d.id = split_part(metadata_->>'document_id', '_', 2)::int)"
    )
    try:
        conn = _pg_connect()
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(f'SELECT count(*) FROM "data_{table}" WHERE {where}')
                n = cur.fetchone()[0]
                removed = 0
                if delete and n:
                    cur.execute(f'DELETE FROM "data_{table}" WHERE {where}')
                    removed = cur.rowcount or 0
        finally:
            conn.close()
    except Exception as e:
        logger.warning("Orphan scan failed on data_%s: %s", table, e)
        return {"backend": "pgvector", "orphans": 0, "removed": 0, "error": str(e)[:200]}
    return {"backend": "pgvector", "table": f"data_{table}", "orphans": n, "removed": removed}


# Counting a vector table without parsing metadata_ on every row. A single pass
# with JSON filters took 15.6 s at 476k rows (the JSON is TOASTed, so each row is
# fetched and parsed); these three take about 1.2 s the first time and the result
# is then served from _stats_cache.
_ROWS_SQL = 'SELECT count(*) FROM "{table}"'
# Served by the partial index _ensure_lookup_indexes builds.
_SUMMARIES_SQL = 'SELECT count(*) FROM "{table}" WHERE metadata_->>\'content_type\' = \'raptor_summary\''
# Distinct documents (doc_<id>_ sources) by hopping through the document_id
# index one distinct value at a time, instead of reading every row.
_DOCUMENTS_SQL = (
    "WITH RECURSIVE ids AS ("
    " (SELECT metadata_->>'document_id' AS d FROM \"{table}\""
    "  ORDER BY (metadata_->>'document_id') USING ~<~ LIMIT 1)"
    " UNION ALL"
    " SELECT (SELECT metadata_->>'document_id' FROM \"{table}\""
    "         WHERE (metadata_->>'document_id') ~>~ ids.d"
    "         ORDER BY (metadata_->>'document_id') USING ~<~ LIMIT 1)"
    " FROM ids WHERE ids.d IS NOT NULL) "
    "SELECT count(DISTINCT substring(d from '^doc_([0-9]+)_')) FROM ids"
)

# How long a table's counts are served before they are counted again. The page
# that shows them asks on every load, and two routes ask at once.
STATS_CACHE_SECONDS = 30.0
_stats_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_stats_locks: Dict[str, threading.Lock] = {}
_stats_guard = threading.Lock()


def passage_from(meta: Dict[str, Any], score=None, at: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Which file a passage came from, as a saved reply records it:
    ``{"document_id", "source", "relevance", "at"}``, or None for a passage
    that belongs to no file (a corpus summary).

    ``score`` is the reranker's. ``at`` is the line that opens the passage in
    a tool's output, so files_given can tell whether the model got that far.
    """
    stored = re.fullmatch(r"(?:doc_)?(\d+)(?:_.*)?", str((meta or {}).get("document_id") or ""))
    if not stored:
        return None
    origin: Dict[str, Any] = {"document_id": int(stored.group(1)), "source": str(meta.get("source_filename") or "")}
    if isinstance(score, (int, float)):
        origin["relevance"] = round(float(score), 3)
    if at:
        origin["at"] = at
    return origin


def files_given(origins, shown: Optional[str] = None) -> List[Dict[str, Any]]:
    """The files behind a set of passages (passage_from), in the order found:
    ``[{"document_id", "source", "passages", "relevance"}]``, with the best
    score of each. With ``shown``, the text the model read, a passage whose
    opening line is not in it is left out. A file read as a whole
    (document_path_resolver.document_at) has no ``passages``."""
    from html import escape
    files: Dict[int, Dict[str, Any]] = {}
    for origin in origins or []:
        at = origin.get("at")
        if shown is not None and at and at not in shown and escape(at, quote=False) not in shown:
            continue
        entry = files.setdefault(origin["document_id"], {
            "document_id": origin["document_id"], "source": origin["source"]})
        if not origin.get("whole"):
            entry["passages"] = entry.get("passages", 0) + 1
        if "relevance" in origin:
            entry["relevance"] = max(origin["relevance"], entry.get("relevance", origin["relevance"]))
    return list(files.values())


def document_vector_stats(document_id, project_id=None, profile: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """{"chunks", "avg_chars"} for one document, counted in the vector table, or
    None when that cannot be read (not pgvector, no table, an error)."""
    if _vector_backend() != "pgvector" or document_id is None:
        return None
    table = _pg_table_name(_store_scope(project_id), profile)
    if not table:
        return None
    pattern = "doc\\_{}\\_%".format(str(document_id).replace("\\", "\\\\"))
    try:
        conn = _pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f'SELECT count(*), COALESCE(avg(length(text)), 0) FROM "data_{table}" '
                    f"WHERE metadata_->>'document_id' LIKE %s ESCAPE '\\' "
                    f"AND COALESCE(metadata_->>'content_type', '') <> 'raptor_summary'",
                    (pattern,),
                )
                chunks, avg_chars = cur.fetchone()
        finally:
            conn.close()
        return {"chunks": int(chunks), "avg_chars": int(round(float(avg_chars or 0)))}
    except Exception as e:
        logger.warning("Could not count vectors for document %s: %s", document_id, e)
        return None


def _count_vector_table(full: str) -> Dict[str, Any]:
    try:
        conn = _pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT to_regclass(%s)", (f"public.{full}",))
                if cur.fetchone()[0] is None:
                    return {"backend": "pgvector", "table": full, "exists": False,
                            "rows": 0, "size_bytes": 0}
                cur.execute(_ROWS_SQL.format(table=full))
                rows = cur.fetchone()[0]
                cur.execute(_SUMMARIES_SQL.format(table=full))
                summaries = cur.fetchone()[0]
                cur.execute(_DOCUMENTS_SQL.format(table=full))
                documents = cur.fetchone()[0]
                cur.execute("SELECT pg_total_relation_size(%s)", (f"public.{full}",))
                size = cur.fetchone()[0]
            # rows: everything in the table; chunks: passages of documents and other
            # indexed text; summaries: RAPTOR corpus summaries, which are not
            # chunks of anything; documents: files with at least one chunk.
            return {"backend": "pgvector", "table": full, "exists": True,
                    "rows": int(rows), "chunks": int(rows) - int(summaries), "summaries": int(summaries),
                    "documents": int(documents), "size_bytes": int(size or 0),
                    "embed_dim": _active_embed_dim()}
        finally:
            conn.close()
    except Exception as e:
        return {"backend": "pgvector", "table": full, "error": str(e)[:200]}


def vector_store_stats(project_id=None, profile: Optional[str] = None, fresh: bool = False) -> Dict[str, Any]:
    """Row counts (all rows, chunks, RAPTOR summaries, documents) and on-disk size
    of the backing vector store.

    Counts are kept for STATS_CACHE_SECONDS; `fresh=True` counts now. Callers that
    arrive while a count is running wait for it and share its answer.
    """
    if _vector_backend() != "pgvector":
        return {"backend": "simple"}
    table = _pg_table_name(project_id, profile)
    if not table:
        return {"backend": "pgvector", "error": "dimension unknown"}
    full = f"data_{table}"

    def cached():
        hit = _stats_cache.get(full)
        if hit and time.monotonic() - hit[0] <= STATS_CACHE_SECONDS:
            return dict(hit[1])
        return None

    if not fresh:
        hit = cached()
        if hit:
            return hit
    with _stats_guard:
        lock = _stats_locks.setdefault(full, threading.Lock())
    with lock:
        if not fresh:
            hit = cached()
            if hit:
                return hit
        stats = _count_vector_table(full)
        if "error" not in stats:
            _stats_cache[full] = (time.monotonic(), stats)
        return dict(stats)


def _index_embedding_meta_path(persist_dir: str) -> str:
    return os.path.join(persist_dir, "embedding_meta.json")


def _embedding_path_counts() -> dict:
    try:
        from backend.utils.embedding_router import get_embedding_router
        return get_embedding_router().path_counts()
    except Exception:
        return {}


def _record_embedding_path(db_document, before: dict, timings: dict) -> None:
    """Note which embedding path indexed this document while the GPU Embedding plugin is on.

    Written to the log, the phase timings and ``file_metadata["embedding_path"]``;
    nothing is written while the plugin is off.
    """
    try:
        from backend.utils.embedding_router import get_embedding_router
        router = get_embedding_router()
        gate = router.plugin_gate()
        if not gate.enabled():
            return
        after = router.path_counts()
        used = {k: after[k] - before.get(k, 0) for k in after if after[k] - before.get(k, 0) > 0}
        status = gate.status()
        record = {"texts": used, "plugin_in_use": status["in_use"], "plugin_reason": status["reason"]}
        timings["embedding_path"] = used
        logger.info("Embedded %s via %s (GPU Embedding plugin: %s)",
                    getattr(db_document, "filename", "?"),
                    ", ".join(f"{k}={v}" for k, v in used.items()) or "nothing", status["reason"])
        meta = json.loads(db_document.file_metadata) if db_document.file_metadata else {}
        if isinstance(meta, dict):
            meta["embedding_path"] = record
            db_document.file_metadata = json.dumps(meta)
    except Exception as e:
        logger.debug(f"Could not record embedding path: {e}")


def _record_index_embedding_model(project_id=None):
    """Stamp the active embedding model onto the index dir (best-effort). Called whenever
    content is indexed, so the sidecar reflects the model the index was actually built with."""
    try:
        from backend.config import get_active_embedding_model
        from backend.services.embedding_prompts import write_meta
        persist_dir = _persist_dir_for(project_id)
        # Merged, so the prompt record beside the model name survives.
        write_meta({"embedding_model": get_active_embedding_model()},
                   _index_embedding_meta_path(persist_dir))
    except Exception as e:
        logger.debug(f"Could not record index embedding model: {e}")


def _check_index_embedding_model(project_id=None) -> bool:
    """True if the index's embedding model matches the active one (dimension-lock). On a
    mismatch, logs an actionable 'reindex required' message and returns False so the caller
    skips vector search instead of hitting a silent dimension-mismatch error. Backfills the
    sidecar when missing (a pre-existing index is assumed to match the current model)."""
    try:
        from backend.config import get_active_embedding_model
        active = get_active_embedding_model()
        path = _index_embedding_meta_path(_persist_dir_for(project_id))
        if not os.path.exists(path):
            _record_index_embedding_model(project_id)  # backfill for pre-existing indexes
            return True
        with open(path) as f:
            stored = (json.load(f) or {}).get("embedding_model")
        # "nomic-embed-text" and "nomic-embed-text:latest" are one model. The active
        # name comes from Ollama's model list, or bare when that list cannot be read.
        from backend.utils.ollama_resource_manager import same_model
        if stored and same_model(stored, active) is not True:
            logger.warning(
                "RAG index was built with embedding model '%s' but the active model is '%s'. "
                "Vector search is disabled until the index is rebuilt (Settings -> reset/reindex). "
                "Returning no results to avoid dimension-mismatch errors.",
                stored, active,
            )
            return False
        return True
    except Exception as e:
        logger.debug(f"Index embedding-model check skipped: {e}")
        return True
_persistence_lock = threading.Lock()


def query_index(query_text, project_id=None, top_k=3):
    try:
        result = get_or_create_index(project_id=project_id)
        index = result[0] if isinstance(result, tuple) else result
        if index:
            query_engine = index.as_query_engine(similarity_top_k=top_k)
            response = query_engine.query(query_text)
            return response
        return None
    except Exception as e:
        logger.error(f"Error querying index: {e}")
        return None

def _sanitize_vector_store_dimensions(storage_context_obj, persist_dir: Optional[str] = None) -> int:
    """Prune embeddings whose dimension != the majority dimension in the store.

    A model switch (e.g. bge-m3 1024-dim -> qwen3-embedding 2560-dim) can leave a
    few stale-dim vectors behind. SimpleVectorStore.query() does np.array(all
    embeddings) and raises "setting an array element with a sequence ... inhomogeneous
    shape" on mixed dims, which kills the ENTIRE vector leg of hybrid search (RAG then
    silently degrades to nothing). The dimension-lock checks the model NAME, not
    per-vector dims, so it misses intra-store contamination. This prunes the minority
    so search survives, and re-persists. Returns the number of vectors removed.
    Wrapped non-fatally — a sanitizer failure must never block index load.
    """
    removed = 0
    try:
        # Only meaningful for SimpleVectorStore: it keeps a plain dict of embeddings and
        # np.array() over mixed dimensions raises. A dimensioned backend (pgvector) makes
        # the failure impossible -- the column has one width, and a model change lands in
        # a differently-named table.
        if _vector_backend() != "simple":
            return 0
        from collections import Counter
        stores = []
        vs = getattr(storage_context_obj, "vector_store", None)
        if vs is not None:
            stores.append(vs)
        vstores = getattr(storage_context_obj, "vector_stores", None)
        if isinstance(vstores, dict):
            stores.extend(vstores.values())

        seen: set = set()
        for store in stores:
            data = getattr(store, "data", None) or getattr(store, "_data", None)
            emb = getattr(data, "embedding_dict", None)
            if not emb or id(emb) in seen:
                continue
            seen.add(id(emb))
            dims = Counter(len(v) for v in emb.values() if isinstance(v, (list, tuple)))
            if len(dims) <= 1:
                continue  # homogeneous — nothing to fix
            majority_dim = dims.most_common(1)[0][0]
            bad = [k for k, v in emb.items()
                   if not isinstance(v, (list, tuple)) or len(v) != majority_dim]
            if not bad:
                continue
            t2r = getattr(data, "text_id_to_ref_doc_id", None)
            meta = getattr(data, "metadata_dict", None)
            for k in bad:
                emb.pop(k, None)
                if isinstance(t2r, dict):
                    t2r.pop(k, None)
                if isinstance(meta, dict):
                    meta.pop(k, None)
            removed += len(bad)
            logger.warning(
                "[DIM-SANITIZE] Pruned %d stale-dimension vector(s) (kept dim=%d, "
                "dropped minority %s) — stale embedding-model leftovers that would crash "
                "vector search. A full reindex is recommended to restore that content.",
                len(bad), majority_dim, dict(dims),
            )
        if removed and persist_dir:
            try:
                storage_context_obj.persist(persist_dir=persist_dir)
                logger.warning("[DIM-SANITIZE] Persisted cleaned vector store to %s", persist_dir)
            except Exception as e:
                logger.error("[DIM-SANITIZE] Failed to persist cleaned store: %s", e)
    except Exception as e:
        logger.error("[DIM-SANITIZE] sanitizer error (non-fatal): %s", e)
    return removed


def get_or_create_index(project_id: Optional[str] = None):
    try:
        from flask import current_app
        flask_available = True
    except ImportError:
        flask_available = False
        current_app = None

    global index, storage_context

    from backend.config import INDEX_ROOT, PROJECT_INDEX_MODE

    _lift_transient_fallback()
    _sync_embed_model()

    index_mode = os.getenv("GUAARDVARK_PROJECT_INDEX_MODE", PROJECT_INDEX_MODE)
    index_root = os.getenv("GUAARDVARK_INDEX_ROOT", INDEX_ROOT)

    key = "global"
    persist_dir = index_root
    
    if index_mode == "per_project" and project_id:
        key = str(project_id)
        persist_dir = contained_path(index_root, str(project_id))

    # Get the global index manager for access_stats tracking
    try:
        from backend.utils.unified_index_manager import get_global_index_manager
        uim = get_global_index_manager()
    except Exception:
        uim = None

    if flask_available and current_app:
        try:
            cache = current_app.config.setdefault("INDEX_CACHE", {})
            if key in cache:
                cached = cache[key]
                index, storage_context = cached["index"], cached["storage_context"]
                if uim:
                    uim.access_stats['total_loads'] += 1
                    uim.access_stats['cache_hits'] += 1
                return index, storage_context, persist_dir
        except RuntimeError:
            logger.debug("No Flask app context available, skipping index cache")
    else:
        logger.debug("Flask not available, skipping index cache")

    _initialize_index(persist_dir)

    if index is not None and storage_context is not None and flask_available and current_app:
        try:
            cache = current_app.config.setdefault("INDEX_CACHE", {})
            cache[key] = {"index": index, "storage_context": storage_context}
            if uim:
                uim.access_stats['total_loads'] += 1
                uim.access_stats['cache_misses'] += 1
                uim.access_stats['index_creates'] += 1
        except (RuntimeError, NameError):
            logger.debug("No Flask app context available for storing index cache")
    else:
        logger.debug("Flask not available or no index, skipping cache storage")
        if uim:
            uim.access_stats['total_loads'] += 1
            uim.access_stats['cache_misses'] += 1

    return index, storage_context, persist_dir


def _initialize_index(storage_path: str):
    global index, storage_context

    with _index_operation_lock:
        _lazy_load_llamaindex()
        _lazy_load_optional_components()

    if index is not None and storage_context is not None:
        current_persist_dir = getattr(storage_context, "persist_dir", None)
        if current_persist_dir and os.path.abspath(
            current_persist_dir
        ) == os.path.abspath(storage_path):
            logger.info(
                f"Index already initialized and storage path matches: {storage_path}. Skipping re-initialization."
            )
            return
        else:
            logger.warning(
                f"Index was previously initialized but with a different storage_path or context. Re-initializing with new path: {storage_path}"
            )
            index = None
            storage_context = None

    logger.info(
        f"Attempting to initialize LlamaIndex from storage path: {storage_path}"
    )
    
    if not isinstance(storage_path, str) or not storage_path:
        logger.error(
            "Invalid storage_path (must be a non-empty string) provided for index initialization."
        )
        index = None
        storage_context = None
        return

    abs_storage_path = os.path.abspath(storage_path)
    
    if "/storage" in abs_storage_path or "\\storage" in abs_storage_path or abs_storage_path.endswith("/storage") or abs_storage_path.endswith("\\storage"):
        from backend.config import INDEX_ROOT
        abs_storage_path = os.path.abspath(INDEX_ROOT)
        logger.warning(f"Prevented use of legacy storage folder, redirecting to {abs_storage_path}")
    
    docstore_file_path = Path(abs_storage_path) / "docstore.json"

    # The vector store is addressed by scope, not by directory. In global mode the
    # persist dir IS the index root; in per_project mode it is a child named for the
    # project, so the directory name is the scope.
    from backend.config import INDEX_ROOT as _INDEX_ROOT
    _project_scope_hint = (
        None
        if os.path.abspath(abs_storage_path) == os.path.abspath(_INDEX_ROOT)
        else os.path.basename(abs_storage_path.rstrip("/\\"))
    )

    should_create_new = False
    if not os.path.isdir(abs_storage_path):
        logger.warning(
            f"Storage directory does not exist: {abs_storage_path}. Will create."
        )
        try:
            os.makedirs(abs_storage_path, exist_ok=True)
            logger.info(f"Created storage directory: {abs_storage_path}")
            should_create_new = True
        except OSError as e:
            logger.error(
                f"Failed to create storage directory {abs_storage_path}: {e}",
                exc_info=True,
            )
            index = None
            storage_context = None
            return
    elif not docstore_file_path.exists():
        logger.warning(
            f"Storage directory {abs_storage_path} exists, but 'docstore.json' (key index file) is missing. Will create new empty index."
        )
        should_create_new = True
    else:
        try:
            import json
            with open(docstore_file_path, 'r') as f:
                docstore_data = json.load(f)
        except (json.JSONDecodeError, UnicodeDecodeError, OSError) as e:
            logger.warning(f"Failed to read or parse docstore.json: {e}. Will create new empty index.")
            should_create_new = True
            docstore_data = {}
        
        if not should_create_new:
            ref_doc_info = docstore_data.get('docstore/ref_doc_info', {})
            if not ref_doc_info:
                # Empty docstore is normal — no documents have been indexed yet.
                # Load it as-is instead of deleting and recreating every restart.
                logger.info(f"Index at {abs_storage_path} exists with no documents yet. Loading as-is.")

    if should_create_new:
            logger.info(f"Creating new empty LlamaIndex structure at: {abs_storage_path}")
            if not _validate_settings():
                logger.error(
                    "Cannot create new index: LLM or Embed Model not properly configured in LlamaIndex global Settings."
                )
                index = None
                storage_context = None
                return
            try:
                docstore_instance = SimpleDocumentStore()
                index_store_instance = SimpleIndexStore()

                storage_defaults = {
                    "docstore": docstore_instance,
                    "index_store": index_store_instance,
                    "persist_dir": abs_storage_path,
                }

                _vs = _make_vector_store(_project_scope_hint)
                if _vs is not None:
                    storage_defaults["vector_store"] = _vs

                storage_context_instance = StorageContext.from_defaults(**storage_defaults)

                index_instance = VectorStoreIndex.from_documents(
                    [],
                    storage_context=storage_context_instance,
                    store_nodes_override=_needs_docstore_nodes(_vs),
                )
                storage_context_instance.persist(persist_dir=abs_storage_path)

                index = index_instance
                storage_context = storage_context_instance
                logger.info(
                    f"Successfully created and persisted new empty index at: {abs_storage_path}"
                )
            except Exception as e:
                logger.error(
                    f"Failed to create or persist new empty index at {abs_storage_path}: {e}",
                    exc_info=True,
                )
                index = None
                storage_context = None
    else:
        try:
            logger.info(f"Attempting to load existing index from: {abs_storage_path}")
            _load_kwargs = {"persist_dir": abs_storage_path}
            _vs_load = _make_vector_store(_project_scope_hint)
            if _vs_load is not None:
                _load_kwargs["vector_store"] = _vs_load
            storage_context_instance = StorageContext.from_defaults(**_load_kwargs)
            index_instance = load_index_from_storage(
                storage_context_instance,
                store_nodes_override=_needs_docstore_nodes(_vs_load)
            )

            index = index_instance
            storage_context = storage_context_instance
            globals()["_index_load_failed"] = False
            # Self-heal mixed-dimension contamination from a past embedding-model switch
            # before any query hits np.array(embeddings) and crashes the vector leg.
            _sanitize_vector_store_dimensions(storage_context_instance, abs_storage_path)
            logger.info(f"Successfully loaded index from {abs_storage_path}")
        except Exception as e:
            # Common case: storage dir has docstore.json but index_store.json was purged,
            # or one of the state files is corrupted. Rather than leaving the index unusable
            # (which cascades into BrainState.is_ready=False and kills the Reflex tier),
            # rebuild an empty index in place so the system can still respond to chat.
            # A first run, or a deliberately cleared store, also fails to load.
            # Only a store that is actually THERE is worth a warning, and only
            # that one is guarded against being overwritten below.
            def _has_content(name: str) -> bool:
                # Existence first: getsize raises on a missing file, which is
                # precisely the case this is here to recognise. ">2" treats an
                # empty "{}" as absent, because that is what a cleared store
                # looks like.
                path = os.path.join(abs_storage_path, name)
                try:
                    return os.path.exists(path) and os.path.getsize(path) > 2
                except OSError:
                    return False

            _existing = [f for f in ("docstore.json", "index_store.json")
                         if _has_content(f)]
            if _existing:
                logger.warning(
                    f"Load failed at {abs_storage_path}: {e}. "
                    f"Storage appears incomplete — rebuilding as an empty index so chat stays alive."
                )
            if not _validate_settings():
                logger.error(
                    "Cannot rebuild index: LLM or Embed Model not properly configured in LlamaIndex global Settings."
                )
                index = None
                storage_context = None
            else:
                try:
                    docstore_instance = SimpleDocumentStore()
                    index_store_instance = SimpleIndexStore()

                    storage_defaults = {
                        "docstore": docstore_instance,
                        "index_store": index_store_instance,
                        "persist_dir": abs_storage_path,
                    }

                    _vs = _make_vector_store(_project_scope_hint)
                    if _vs is not None:
                        storage_defaults["vector_store"] = _vs

                    storage_context_instance = StorageContext.from_defaults(**storage_defaults)
                    index_instance = VectorStoreIndex.from_documents(
                        [],
                        storage_context=storage_context_instance,
                        store_nodes_override=_needs_docstore_nodes(_vs),
                    )

                    # Deliberately NOT persisted. Keeping chat alive needs an index
                    # object in memory; it does not need the empty one written over
                    # the files that failed to load. Persisting here turned a
                    # transient read failure into permanent deletion -- and the
                    # likeliest cause of that read failure is a half-written file
                    # from a previous persist, so the recovery destroyed exactly
                    # what a retry would have recovered. On a file-backed store
                    # that is the entire index.
                    #
                    # Left alone, a restart retries the load and an operator can
                    # inspect what is actually on disk.
                    index = index_instance
                    storage_context = storage_context_instance

                    # Treating a first run as corruption would suppress every
                    # persist for the life of the process and log an error about
                    # data loss that has not happened.
                    globals()["_index_load_failed"] = bool(_existing)
                    if not _existing:
                        logger.info(
                            "No index store at %s; starting a fresh one.", abs_storage_path
                        )
                    else:
                        logger.error(
                            "Index load failed at %s but a store IS present (%s); serving an "
                            "EMPTY in-memory index so chat stays up. The on-disk store was NOT "
                            "overwritten and NOT repaired. Inspect it and restart.",
                            abs_storage_path, ", ".join(_existing),
                        )
                except Exception as rebuild_err:
                    logger.error(
                        f"Rebuild after load failure also failed at {abs_storage_path}: {rebuild_err}",
                        exc_info=True,
                    )
                    index = None
                    storage_context = None


# Passages sharing at least this part of the shorter one's word 3-grams are compared as
# possible copies. The thresholds in config count a pair sharing under half as distinct.
COPY_WORDING_SHARE = 0.25


def _passages_sharing_wording(texts: List[str]) -> List[int]:
    """Indexes of the texts that share wording with another one, in order."""
    grams = []
    for text in texts:
        # Chinese, Japanese and Korean are compared by character: they have no spaces between words.
        words = re.findall(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]|\w+", text.lower())
        size = min(3, len(words))
        grams.append({tuple(words[k:k + size]) for k in range(len(words) - size + 1)} if words else set())
    alike = set()
    for i in range(len(texts)):
        for j in range(i + 1, len(texts)):
            shorter = min(len(grams[i]), len(grams[j]))
            shared = len(grams[i] & grams[j])
            if texts[i] == texts[j] or (shorter and shared >= COPY_WORDING_SHARE * shorter):
                alike.update((i, j))
    return sorted(alike)


def deduplicate_chunks(chunks: list, similarity_threshold: float = None) -> list:
    """Remove near-duplicate retrieved chunks based on embedding similarity.

    Embeds with the ACTIVE embedding model (same vector space as the index) via the
    EmbeddingRouter's single batched call — not a hardcoded second model in an O(N)
    loop. The threshold is model-aware (cosine distributions differ per model). Dedup
    is best-effort: on any failure or shape mismatch the original chunks are returned
    unchanged (we never drop retrieval results because dedup couldn't run).
    """
    if len(chunks) <= 1:
        return chunks

    everything = chunks
    try:
        from backend.config import get_active_embedding_model, get_dedup_threshold
        from backend.utils.embedding_router import get_embedding_router

        active_model = get_active_embedding_model()
        threshold = similarity_threshold if similarity_threshold is not None else get_dedup_threshold(active_model)

        overlay = get_active_rag_params()
        if "dedup_threshold" in overlay:
            threshold = overlay["dedup_threshold"]

        texts = [
            (c.get("text", "") if isinstance(c, dict) else getattr(c, "text", str(c)))[:500]
            for c in chunks
        ]

        # Only passages that share wording can be copies. Without a graphics card the
        # model takes about 0.2 s for each passage, so the others are not embedded.
        alike = _passages_sharing_wording(texts)
        if not alike:
            return chunks
        everything, chunks, texts = chunks, [chunks[i] for i in alike], [texts[i] for i in alike]

        # One batched call against the active model (correct vector space), instead of
        # N sequential calls to a hardcoded model.
        embeddings = get_embedding_router().get_embeddings_batch(texts)

        # Negative-case guard: router must return one non-empty vector per text. Anything
        # else (down router, partial batch) → skip dedup rather than build a bad matrix.
        if (not embeddings or len(embeddings) != len(texts)
                or any(not e for e in embeddings)):
            logger.warning(
                "Chunk dedup skipped: embedding shape mismatch "
                f"(got {len(embeddings) if embeddings else 0}, expected {len(texts)}, model={active_model})"
            )
            return everything

        import numpy as np
        emb_array = np.array(embeddings)
        norms = np.linalg.norm(emb_array, axis=1, keepdims=True)
        norms[norms == 0] = 1
        normalized = emb_array / norms
        sim_matrix = normalized @ normalized.T

        keep = set(range(len(chunks)))
        for i in range(len(chunks)):
            if i not in keep:
                continue
            for j in range(i + 1, len(chunks)):
                if j not in keep:
                    continue
                if sim_matrix[i][j] > threshold:
                    score_i = chunks[i].get("score", 0) if isinstance(chunks[i], dict) else getattr(chunks[i], "score", 0)
                    score_j = chunks[j].get("score", 0) if isinstance(chunks[j], dict) else getattr(chunks[j], "score", 0)
                    keep.discard(j if score_i >= score_j else i)

        dropped = {alike[i] for i in range(len(chunks)) if i not in keep}
        deduped = [c for i, c in enumerate(everything) if i not in dropped]
        if dropped:
            logger.info(
                f"Deduplicated {len(everything)} chunks to {len(deduped)} "
                f"(model={active_model}, threshold={threshold})"
            )
        return deduped

    except Exception as e:
        logger.warning(f"Chunk deduplication failed: {e}")
        return everything


def _expand_query(query: str) -> Optional[str]:
    """One cheap LLM paraphrase for the query_expansion param. Fail-soft: None."""
    try:
        from flask import current_app
        llm = current_app.config.get("LLAMA_INDEX_LLM")
        if llm is None:
            return None
        resp = llm.complete(
            "Rewrite this search query using different words but the same meaning. "
            "Return ONLY the rewritten query, nothing else.\nQuery: " + query[:500]
        )
        text = str(resp).strip().strip('"')
        if text and text.lower() != query.lower():
            return text[:500]
    except Exception as e:
        logger.debug(f"Query expansion failed: {e}")
    return None


# The second, deeper look of the vector leg when duplicates crowded the first:
# this many times the candidate count, up to the cap. Measured 2026-12-03 on an
# index holding five copies of a 971-file set: 12 to 20 candidates came back as
# 3 to 10 distinct passages.
WIDE_VECTOR_PASS_FACTOR = 5
WIDE_VECTOR_PASS_MAX = 100


class _VectorScores:
    """The vector leg, keeping each node's own similarity to the query.

    Fusion rescales every leg's scores to 0-1 within the one query, so the best
    passage scores 1.0 however unrelated it is; only the leg's own cosine says
    how close the passage really is.
    """

    def __init__(self, retriever):
        self._retriever = retriever
        self.scores: Dict[str, float] = {}

    def _keep(self, nodes):
        for nws in nodes or []:
            node_id = getattr(getattr(nws, "node", None), "node_id", None)
            if node_id is not None and nws.score is not None:
                self.scores[node_id] = max(float(nws.score), self.scores.get(node_id, -1.0))
        return nodes

    def retrieve(self, query):
        return self._keep(self._retriever.retrieve(query))

    def _retrieve(self, query):
        return self.retrieve(query)

    async def aretrieve(self, query):
        return self._keep(await self._retriever.aretrieve(query))

    async def _aretrieve(self, query):
        return await self.aretrieve(query)


# A word of the message is rare when at most this share of the index's passages
# (and at least 3) contain it.
RARE_WORD_SHARE = 0.01


def _stored_similarity(table: str, query: str, node_ids: List[str]) -> Dict[str, float]:
    """Cosine between the query and the stored vectors of `node_ids`, for passages
    only the keyword leg found. Empty when it cannot be read."""
    vec = _get_cached_query_embedding(query)
    if not vec or not node_ids:
        return {}
    try:
        from psycopg2 import sql as pgsql
        conn = _pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(pgsql.SQL(
                    "SELECT node_id, 1 - (embedding <=> %s::vector) FROM {} WHERE node_id = ANY(%s)"
                ).format(pgsql.Identifier(f"data_{table}")),
                    ("[" + ",".join(repr(float(x)) for x in vec) + "]", list(node_ids)))
                return {nid: float(sim) for nid, sim in cur.fetchall() if sim is not None}
        finally:
            conn.close()
    except Exception as e:
        logger.debug("Stored similarity unavailable (%s)", e)
        return {}


def _reuse_stored_embeddings(nodes: list, project_id=None) -> int:
    """Give each node the vector already stored for the same text, so identical
    content is embedded once. Returns how many nodes were filled.

    A copy of a file, or a boilerplate section shared by many files, produces
    chunks whose text is byte-for-byte one already in the table: 45.5% of the
    chunks of one 476k-chunk index. The stored text is exactly what was embedded
    (re-embedding it gives cosine 1.0000 against the stored vector), so the
    vector can be copied. Only rows written by the current embedding model are
    used: every node is stamped with the model, and rows without the stamp, or
    with another model's, are ignored. Nodes left without a vector are embedded
    by the insert as before.
    """
    if _vector_backend() != "pgvector" or not nodes:
        return 0
    try:
        from backend.config import get_active_embedding_model
        model = str(get_active_embedding_model() or "")
        table = _pg_table_name(_store_scope(project_id), None)
        if not model or not table:
            return 0
        by_hash: Dict[str, list] = {}
        for node in nodes:
            node.metadata["embed_model"] = model
            for attr in ("excluded_embed_metadata_keys", "excluded_llm_metadata_keys"):
                keys = getattr(node, attr, None)
                if isinstance(keys, list) and "embed_model" not in keys:
                    keys.append("embed_model")
            if getattr(node, "embedding", None) is None:
                text = getattr(node, "text", None) or ""
                if text:
                    by_hash.setdefault(hashlib.md5(text.encode("utf-8")).hexdigest(), []).append(node)
        if not by_hash:
            return 0
        from psycopg2 import sql as pgsql
        filled = 0
        conn = _pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute(pgsql.SQL(
                    "SELECT DISTINCT ON (md5(text)) md5(text), embedding::text FROM {} "
                    "WHERE md5(text) = ANY(%s) AND metadata_->>'embed_model' = %s"
                ).format(pgsql.Identifier(f"data_{table}")), (list(by_hash), model))
                for digest, vector in cur.fetchall():
                    values = [float(x) for x in vector.strip("[]").split(",")]
                    for node in by_hash.get(digest, ()):
                        node.embedding = list(values)
                        filled += 1
        finally:
            conn.close()
        if filled:
            logger.debug("Reused stored vectors for %d of %d chunk(s)", filled, len(nodes))
        return filled
    except Exception as e:
        logger.debug("Stored vectors not reused (%s)", e)
        return 0


# No chunk of a document goes in larger than this, whichever chunker made it.
# An embedding model reads the first couple of thousand tokens of what it is
# given and drops the rest without a word, so the tail of a larger chunk is in
# the table but not in its vector. Source code kept whole on purpose is exempt.
MAX_NODE_CHARS = 8000


def _split_oversized_nodes(nodes: list) -> list:
    """Replace each node over MAX_NODE_CHARS with pieces at the data-chunk size,
    same metadata and source, each carrying the node's contextual prefix."""
    from backend.utils.enhanced_rag_chunking import DATA_CHUNK_CHARS, DATA_LANGUAGES, split_to_cap
    out, split = [], 0
    for node in nodes:
        text = node.get_content() if hasattr(node, "get_content") else getattr(node, "text", "")
        meta = getattr(node, "metadata", None) or {}
        language = str(meta.get("programming_language") or meta.get("language") or "").lower()
        source_code = meta.get("content_type") == "code" and language not in DATA_LANGUAGES and language not in ("", "text")
        if len(text) <= MAX_NODE_CHARS or source_code:
            out.append(node)
            continue
        try:
            from llama_index.core.schema import TextNode
            raw = meta.get("original_text")
            prefix = text[:len(text) - len(raw)] if isinstance(raw, str) and raw and text.endswith(raw) else ""
            base = getattr(node, "ref_doc_id", None) or getattr(node, "node_id", "node")
            for piece in split_to_cap(raw if prefix else text, DATA_CHUNK_CHARS):
                if not piece.strip():
                    continue
                piece_meta = dict(meta)
                if "original_text" in piece_meta:
                    piece_meta["original_text"] = piece
                out.append(TextNode(
                    text=prefix + piece,
                    id_=f"{base}_{hashlib.md5(piece.encode('utf-8', 'replace')).hexdigest()[:8]}",
                    metadata=piece_meta,
                    relationships=dict(getattr(node, "relationships", {}) or {}),
                    excluded_embed_metadata_keys=list(getattr(node, "excluded_embed_metadata_keys", []) or []),
                    excluded_llm_metadata_keys=list(getattr(node, "excluded_llm_metadata_keys", []) or []),
                ))
            split += 1
        except Exception as e:
            logger.warning("Could not split an oversized chunk (%d chars): %s", len(text), e)
            out.append(node)
    if split:
        logger.info("Split %d oversized chunk(s) into %d", split, len(out) - (len(nodes) - split))
    return out


def exact_words_count(query: str, project_id=None, cap: int = 1000) -> Optional[int]:
    """How many indexed passages hold the query's words together, in order
    (English stems, stop words aside), up to `cap`; None when that cannot be
    told: not pgvector, no table, or a query that is a question rather than a
    name or short phrase (more than four content words), where a miss means
    nothing: "Apollo 13 oxygen tank failure cause" appears nowhere as a phrase
    and its answer was still the first passage returned.
    """
    if _vector_backend() != "pgvector" or not (query or "").strip():
        return None
    table = _pg_table_name(_store_scope(project_id), None)
    if not table:
        return None
    try:
        from psycopg2 import sql as pgsql
        conn = _pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT numnode(phraseto_tsquery('english', %s))", (query,))
                nodes = cur.fetchone()[0]
                # numnode counts operators too: n words joined in a phrase make 2n-1 nodes.
                if nodes == 0 or nodes > 7:
                    return None
                cur.execute(pgsql.SQL(
                    "SELECT count(*) FROM (SELECT 1 FROM {} WHERE text_search_tsv @@ "
                    "phraseto_tsquery('english', %s) LIMIT %s) s"
                ).format(pgsql.Identifier(f"data_{table}")), (query, cap))
                return int(cur.fetchone()[0])
        finally:
            conn.close()
    except Exception as e:
        logger.debug("Exact-words count unavailable (%s)", e)
        return None


def _passages_sharing_rare_words(table: str, query: str, node_ids: List[str]) -> Optional[set]:
    """The node ids among `node_ids` that contain a word of the query found in at
    most max(3, RARE_WORD_SHARE) of the table's passages, or None when that cannot
    be checked.

    Words are Postgres English lexemes, so stop words drop out and "released"
    meets "release". A name or term the question shares with a passage holds it
    even when the embedding scores the two far apart ("What colour is the ledger
    Tobias Wren uses?"); a word most passages contain says nothing.
    """
    try:
        from psycopg2 import sql as pgsql
        tbl = pgsql.Identifier(f"data_{table}")
        conn = _pg_connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT lexeme FROM unnest(to_tsvector('english', %s))", (query,))
                words = [r[0] for r in cur.fetchall()]
                if not words:
                    return set()
                cur.execute("SELECT reltuples::bigint FROM pg_class WHERE oid = to_regclass(%s)",
                            (pgsql.Identifier(f"data_{table}").as_string(cur),))
                row = cur.fetchone()
                total = row[0] if row and row[0] and row[0] > 0 else None
                if total is None:
                    cur.execute(pgsql.SQL("SELECT count(*) FROM {}").format(tbl))
                    total = cur.fetchone()[0]
                cap = max(3, int(total * RARE_WORD_SHARE))
                rare = []
                for w in words:
                    cur.execute(pgsql.SQL(
                        "SELECT count(*) FROM (SELECT 1 FROM {} WHERE text_search_tsv @@ "
                        "quote_literal(%s)::tsquery LIMIT %s) s").format(tbl), (w, cap + 1))
                    if cur.fetchone()[0] <= cap:
                        rare.append(w)
                if not rare:
                    return set()
                cur.execute(pgsql.SQL(
                    "SELECT node_id FROM {} WHERE node_id = ANY(%s) AND text_search_tsv @@ ANY("
                    "SELECT quote_literal(w)::tsquery FROM unnest(%s::text[]) w)").format(tbl),
                    (list(node_ids), rare))
                return {r[0] for r in cur.fetchall()}
        finally:
            conn.close()
    except Exception as e:
        logger.debug("Shared-word check unavailable (%s); passages left unjudged", e)
        return None


def _judge_by_vector_score(results: List[Dict[str, Any]], query: str, table: Optional[str],
                           trace: Dict[str, Any]) -> None:
    """Mark each passage ``vector_related`` True or False against the active
    embedding model's floor (config.VECTOR_RELEVANCE_FLOORS).

    For a search the cross-encoder did not score. A passage below the floor
    stays related when it shares a rare word with the query. Nothing is marked
    when the model has no floor or the index cannot be read, which keeps every
    passage, as before. reranker.drop_unrelated acts on the marks.
    """
    from backend.config import get_active_embedding_model, get_vector_relevance_floor
    floor = get_vector_relevance_floor(trace.get("embedding_model") or get_active_embedding_model())
    judged = [r for r in results if "vector_score" in r]
    if not floor or not judged or not table:
        return
    unscored = [r["node_id"] for r in judged if r["vector_score"] is None]
    if unscored:
        stored = _stored_similarity(table, query, unscored)
        for r in judged:
            if r["vector_score"] is None and r["node_id"] in stored:
                r["vector_score"] = stored[r["node_id"]]
    low = [r for r in judged if r["vector_score"] is None or r["vector_score"] < floor]
    shared: Optional[set] = set()
    if low:
        shared = _passages_sharing_rare_words(table, query, [r["node_id"] for r in low])
        if shared is None:
            return
    low_ids = {id(r) for r in low}
    for r in judged:
        r["vector_related"] = id(r) not in low_ids or r["node_id"] in shared
    trace["vector_floor"] = floor
    trace["vector_unrelated"] = sum(1 for r in judged if not r["vector_related"])


def search_with_llamaindex(
    query: str,
    max_chunks: Optional[int] = None,
    project_id: Optional[int] = None,
    filters: Optional[Dict[str, Any]] = None,
    with_trace: bool = False,
    profile: Optional[str] = None,
):
    """Hybrid retrieval over the knowledge index.

    Returns a list of {text, score, metadata, node_id} chunks. When `with_trace`
    is set, returns {"results": [...], "trace": {...}} instead — the trace records
    which retrieval legs actually ran, so a degraded answer is distinguishable
    from a bad one. `filters` are metadata equality filters ANDed with the
    project scope.
    """
    global index

    trace: Dict[str, Any] = {
        "legs": [],
        "fusion": None,
        "degraded": False,
        "degraded_reason": None,
        "eff_alpha": None,
        "base_alpha": None,
        "top_k": None,
        "embedding_model": None,
        "embedding_dims": None,
        "mmr_applied": False,
        "rerank": None,
        "dedup_removed": 0,
        "profile": None,
        "project_scope": "global" if project_id is None else str(project_id),
        "filters": dict(filters) if filters else {},
        "returned": 0,
        "error": None,
    }

    def _out(results):
        trace["returned"] = len(results)
        return {"results": results, "trace": trace} if with_trace else results

    try:
        _follow_recorded_prompts()
        with _index_operation_lock:
            local_index = index
            if local_index is None or vector_store_fallback_reason():
                if local_index is None:
                    logger.warning("search_with_llamaindex: Index not available, attempting to load...")
                # On the stand-in store this is also where the index leaves it.
                get_or_create_index(project_id=str(project_id) if project_id else None)
                local_index = index

        if local_index is None:
            logger.error("search_with_llamaindex: Failed to load index")
            trace["error"] = "index_unavailable"
            return _out([])

        # A named profile is read from its own table; every leg below (vector,
        # keyword, the shared-word check) then reads the same projection.
        from backend.services.index_profiles import BASE_PROFILE
        if profile and profile != BASE_PROFILE:
            try:
                local_index = profile_index(profile, project_id)
                trace["projection"] = profile
            except ProfileUnavailable as e:
                logger.warning("Profile %s unavailable, searching the base index: %s", profile, e)
                trace["projection"] = BASE_PROFILE
                trace["profile_unavailable"] = str(e)
                profile = None

        if not query or not isinstance(query, str):
            logger.warning("search_with_llamaindex: Invalid query input")
            trace["error"] = "invalid_query"
            return _out([])

        # Dimension-lock: refuse vector search if the index was built with a different
        # embedding model (proactive + actionable, vs. the old silent post-hoc empty return).
        if not _check_index_embedding_model(project_id):
            trace["error"] = "embedding_model_mismatch"
            trace["degraded"] = True
            trace["degraded_reason"] = (
                "index built with a different embedding model; vector search refused"
            )
            return _out([])

        # The configured store may have been swapped for an empty in-memory one at
        # build time. Retrieval keeps working in that state and returns ordinary
        # looking results from nothing, so it has to be said out loud here.
        _vs_fallback = vector_store_fallback_reason()
        if _vs_fallback:
            trace["vector_store"] = "simple_fallback"
            trace["degraded"] = True
            trace["degraded_reason"] = (
                f"persisted vector index NOT in use — {_vs_fallback}"
            )
            # The trace alone is not enough: with_trace=True is passed by exactly
            # one caller in the tree, so chat, the generation pipeline and the
            # eval harness all take the bare list and never see `degraded`. Log it
            # once per process at WARNING so the condition is at least visible
            # somewhere an operator looks.
            global _fallback_warned
            if not _fallback_warned:
                _fallback_warned = True
                logger.warning(
                    "RAG degraded: answering from an EMPTY in-memory vector store "
                    "— %s. The persisted index is NOT being consulted.", _vs_fallback,
                )

        # Layered RAG params (autoresearch): experiment override > explicit
        # max_chunks argument > promoted active config > legacy default (5).
        # The overlay already merges promoted+experiment (experiment wins) and
        # clamps values; an empty overlay means "behave exactly as pre-layer".
        overlay = get_active_rag_params()
        exp_config = get_experiment_config()
        if exp_config and "top_k" in exp_config:
            effective_top_k = overlay["top_k"]
        elif max_chunks is not None:
            effective_top_k = max(1, min(int(max_chunks), 50))
        elif "top_k" in overlay:
            effective_top_k = overlay["top_k"]
        else:
            effective_top_k = 5
        # Reranking (the cross-encoder, else MMR) defaults on; an experiment or
        # a promoted config may turn it off. The env switches stay the
        # operator's master allow: an overlay True cannot force on a reranker
        # the operator disabled.
        rerank_on = bool(overlay.get("reranking_enabled", True))

        prof_params: Dict[str, Any] = {}
        try:
            from backend.services.index_profiles import resolve_retrieval_params
            prof_params = resolve_retrieval_params(profile)
            trace["profile"] = prof_params.get("profile")
        except Exception as e:
            logger.debug("index profile unavailable (%s); using global params", e)

        # Precedence: experiment > explicit max_chunks > profile > overlay > default.
        # A profile must not override an autoresearch experiment, or the experiment
        # would be measuring the profile instead of the change under test.
        if prof_params and max_chunks is None and not (exp_config and "top_k" in exp_config) \
                and "top_k" not in overlay:
            effective_top_k = int(prof_params.get("top_k") or effective_top_k)

        trace["top_k"] = effective_top_k
        try:
            from backend.config import get_active_embedding_model
            trace["embedding_model"] = get_active_embedding_model()
            # The prompt the query is embedded with (None: the index has none).
            trace["query_prompt"] = _client_prompts(getattr(local_index, "_embed_model", None))[0]
        except Exception:
            pass

        # Metadata scope: project id (when scoped) ANDed with any caller-supplied
        # equality filters. A filter the store cannot apply must not be silently
        # dropped -- it is recorded in the trace so the caller can see it failed.
        _filter_pairs = []
        if project_id is not None:
            _filter_pairs.append(("project_id", str(project_id)))
        for _k, _v in (filters or {}).items():
            if _v is not None:
                _filter_pairs.append((str(_k), str(_v)))

        # Filtering happens after fusion (the sparse leg cannot filter), so retrieve a
        # wider pool when a filter is set -- otherwise an unfiltered top_k can arrive
        # entirely non-matching and the caller gets nothing for no good reason.
        try:
            from backend.utils.reranker import is_enabled as _rerank_enabled
            _widen_for_rerank = _rerank_enabled() and rerank_on
        except Exception:
            _widen_for_rerank = False
        # A reranker handed exactly top_k candidates cannot improve anything, and a
        # post-fusion filter needs spare candidates to survive. Both want a wider pool.
        _widened = bool(_filter_pairs or _widen_for_rerank)
        candidate_top_k = min(50, effective_top_k * 4) if _widened else effective_top_k
        trace["candidate_top_k"] = candidate_top_k

        if _filter_pairs:
            try:
                from llama_index.core.vector_stores.types import MetadataFilters, MetadataFilter, FilterOperator
                # The caller's own filters as equalities (a project_id among them
                # included); the project_id argument becomes the scope below.
                _eq = [MetadataFilter(key=str(_k), value=str(_v), operator=FilterOperator.EQ)
                       for _k, _v in (filters or {}).items() if _v is not None]
                if project_id is not None:
                    if _vector_backend() == "pgvector":
                        # The project's rows, or a corpus summary that belongs to
                        # no project (in_project_scope). The file-backed store
                        # cannot nest filters; there the post-fusion check below
                        # is the only one that admits such summaries.
                        _eq.insert(0, MetadataFilters(condition="or", filters=[
                            MetadataFilter(key="project_id", value=str(project_id),
                                           operator=FilterOperator.EQ),
                            MetadataFilters(condition="and", filters=[
                                MetadataFilter(key="content_type", value="raptor_summary",
                                               operator=FilterOperator.EQ),
                                MetadataFilter(key="project_id", value=None,
                                               operator=FilterOperator.IS_EMPTY),
                            ]),
                        ]))
                    else:
                        _eq.insert(0, MetadataFilter(key="project_id", value=str(project_id),
                                                     operator=FilterOperator.EQ))
                metadata_filters = MetadataFilters(filters=_eq)
                base_retriever = local_index.as_retriever(similarity_top_k=candidate_top_k, filters=metadata_filters)
                trace["filters_applied"] = True
            except Exception:
                logger.debug("search_with_llamaindex: MetadataFilters not available, falling back to unfiltered")
                base_retriever = local_index.as_retriever(similarity_top_k=candidate_top_k)
                trace["filters_applied"] = False
                trace["degraded"] = True
                trace["degraded_reason"] = "metadata filters unavailable; results are UNFILTERED"
        else:
            base_retriever = local_index.as_retriever(similarity_top_k=candidate_top_k)
            trace["filters_applied"] = None
        vector_scores = _VectorScores(base_retriever)
        base_retriever = vector_scores
        # Hybrid search: add BM25 retrieval alongside vector search.
        # Promoted/experiment alpha wins; env var is the legacy default.
        hybrid_alpha = overlay.get(
            "hybrid_search_alpha",
            float(os.environ.get("GUAARDVARK_HYBRID_SEARCH_ALPHA", "0.3")),
        )
        retriever = base_retriever  # Default to vector-only
        bm25_retriever = None
        use_query_embedding = True  # False only when we fall back to BM25-only (no vector leg)
        trace["base_alpha"] = hybrid_alpha
        trace["legs"] = ["vector"]
        trace["fusion"] = "vector_only"

        if hybrid_alpha > 0.0 and storage_context is not None:
            try:
                from llama_index.core.retrievers import QueryFusionRetriever

                bm25_retriever = _get_sparse_retriever(
                    storage_context, candidate_top_k, project_id=project_id, profile=profile
                )
                if bm25_retriever is None:
                    raise ImportError("no sparse retriever available")

                # Resource-pressure fallback: under VRAM/RAM pressure, skip the vector leg
                # entirely (no query embedding) and serve BM25-only rather than thrash.
                # Not when the embedder is already loaded: a query then costs no new
                # VRAM, and with gpt-oss:20b resident on a 16 GB card free VRAM sits
                # under the floor, so every chat search was BM25-only (2026-10-19).
                if _under_resource_pressure() and not _query_embedder_resident():
                    logger.warning(
                        "RAG degraded: resource pressure → BM25-only retrieval (vector embedding skipped)"
                    )
                    retriever = bm25_retriever
                    use_query_embedding = False  # don't embed the query under pressure
                    trace["legs"] = ["bm25"]
                    trace["fusion"] = "bm25_only"
                    trace["degraded"] = True
                    trace["degraded_reason"] = (
                        "resource pressure (low free VRAM or high RAM): vector leg skipped, "
                        "BM25-only results"
                    )
                else:
                    # Effective vector weight (alpha). Adaptive per-query unless disabled.
                    eff_alpha = hybrid_alpha
                    if os.environ.get("GUAARDVARK_HYBRID_ADAPTIVE_ALPHA", "true").lower() == "true":
                        eff_alpha = _adaptive_alpha(query if isinstance(query, str) else "", hybrid_alpha)
                    eff_alpha = max(0.0, min(1.0, eff_alpha))

                    try:
                        # relative_score is the only fusion mode that honors retriever_weights.
                        # Order matches retrievers=[vector, bm25] → [eff_alpha, 1-eff_alpha].
                        # use_async=False: the default runs both legs through a
                        # nested event loop, which inside a request thread failed
                        # every chat retrieval ("Detected nested async") and then
                        # left the vector store's asyncpg connection mid-operation
                        # for every later call. The sync path uses the store's
                        # psycopg2 engine; two legs in sequence cost milliseconds.
                        retriever = QueryFusionRetriever(
                            retrievers=[base_retriever, bm25_retriever],
                            similarity_top_k=candidate_top_k,
                            num_queries=1,
                            mode="relative_score",
                            retriever_weights=[eff_alpha, 1.0 - eff_alpha],
                            use_async=False,
                        )
                        trace["legs"] = ["vector", "bm25"]
                        trace["fusion"] = "relative_score"
                        trace["eff_alpha"] = eff_alpha
                    except (TypeError, ValueError) as weight_err:
                        # Older llama-index without relative_score/retriever_weights → plain RRF.
                        logger.debug(f"Weighted fusion unavailable ({weight_err}); using reciprocal_rerank")
                        retriever = QueryFusionRetriever(
                            retrievers=[base_retriever, bm25_retriever],
                            similarity_top_k=candidate_top_k,
                            num_queries=1,
                            mode="reciprocal_rerank",
                            use_async=False,
                        )
                        trace["legs"] = ["vector", "bm25"]
                        trace["fusion"] = "reciprocal_rerank"
                        trace["eff_alpha"] = None
                    logger.info(
                        f"Hybrid search (vector={eff_alpha:.2f}, bm25={1.0 - eff_alpha:.2f}, base_alpha={hybrid_alpha})"
                    )
            except ImportError:
                logger.warning("BM25Retriever not available, using vector-only search")
                trace["degraded"] = True
                trace["degraded_reason"] = (
                    "hybrid requested (alpha=%.2f) but BM25 is unavailable; vector-only results"
                    % hybrid_alpha
                )
            except Exception as e:
                logger.warning(f"Hybrid search setup failed, using vector-only: {e}")
                trace["degraded"] = True
                trace["degraded_reason"] = (
                    "hybrid requested (alpha=%.2f) but the sparse leg failed (%s); vector-only results"
                    % (hybrid_alpha, str(e)[:120])
                )

        from llama_index.core.schema import QueryBundle

        if isinstance(query, str):
            query_bundle = QueryBundle(query_str=query)
            # Reuse a cached query embedding so the vector leg skips re-embedding. Skipped
            # under resource pressure (BM25-only path embeds nothing).
            if use_query_embedding:
                cached_vec = _get_cached_query_embedding(query)
                if cached_vec is not None:
                    query_bundle.embedding = cached_vec
                    try:
                        trace["embedding_dims"] = len(cached_vec)
                    except TypeError:
                        pass
        else:
            query_bundle = query

        nodes = retriever.retrieve(query_bundle)

        # The keyword leg answers errors with an empty list; the trace must not
        # keep naming a leg that did not run.
        _sparse = bm25_retriever
        _sparse_error = getattr(_sparse, "last_error", None) if "bm25" in trace["legs"] else None
        if _sparse_error:
            trace["legs"] = [leg for leg in trace["legs"] if leg != "bm25"]
            trace["fusion"] = "vector_only" if trace["legs"] else "none"
            trace["sparse_error"] = _sparse_error
            trace["degraded"] = True
            trace["degraded_reason"] = f"keyword leg failed ({_sparse_error}); vector-only results"
        elif "bm25" in trace["legs"] and _sparse is not None and hasattr(_sparse, "last_count"):
            trace["sparse_hits"] = _sparse.last_count

        # query_expansion (autoresearch param, default off): one LLM paraphrase,
        # union the two retrievals; downstream dedup removes the overlap.
        if overlay.get("query_expansion") and isinstance(query, str):
            expanded = _expand_query(query)
            if expanded:
                try:
                    nodes.extend(retriever.retrieve(QueryBundle(query_str=expanded)))
                except Exception as e:
                    logger.debug(f"Expanded-query retrieval failed: {e}")

        # Metadata filters must hold for every returned node, not just the ones the
        # vector store filtered. BM25Retriever has no filter support, so fusion
        # re-admits nodes the vector leg excluded -- including nodes from other
        # projects. Enforce the scope here, where both legs have already landed.
        if _filter_pairs:
            def _passes(nws):
                n = nws.node if hasattr(nws, "node") else nws
                md = getattr(n, "metadata", None) or {}
                # The project scope admits corpus summaries that belong to no
                # project (in_project_scope); the other filters are equalities.
                return all(in_project_scope(md, v) if k == "project_id" else str(md.get(k)) == v
                           for k, v in _filter_pairs)

            _pre_filter = len(nodes)
            nodes = [n for n in nodes if _passes(n)]
            trace["filtered_out"] = _pre_filter - len(nodes)
            trace["filters_applied"] = True

        def _as_result(node_with_score):
            node = node_with_score.node if hasattr(node_with_score, 'node') else node_with_score
            score = node_with_score.score if hasattr(node_with_score, 'score') else 0.0
            result = {
                'text': node.get_content(),
                'score': score,
                'metadata': node.metadata if hasattr(node, 'metadata') else {},
                'node_id': node.node_id if hasattr(node, 'node_id') else None
            }
            if 'source_filename' not in result['metadata']:
                result['metadata']['source_filename'] = result['metadata'].get('filename', 'Unknown')
            if "vector" in trace["legs"]:
                # None: only the keyword leg found it.
                result["vector_score"] = vector_scores.scores.get(result["node_id"])
            return result

        results = [_as_result(n) for n in nodes]

        logger.info(
            f"search_with_llamaindex retrieved {len(results)} results "
            f"(query_len={len(query)}, project_id={project_id})"
        )

        # Deduplicate near-identical chunks
        _pre_dedup = len(results)
        _fetched = {r["node_id"] for r in results}
        results = deduplicate_chunks(results)
        trace["dedup_removed"] = _pre_dedup - len(results)

        # Copies of the same files fill the candidate list with one passage many
        # times over. When half or more were duplicates, the vector leg looks
        # once more, further down, and what it adds is deduplicated again.
        if ("vector" in trace["legs"] and _pre_dedup >= 4
                and trace["dedup_removed"] * 2 >= _pre_dedup):
            try:
                _inner = vector_scores._retriever
                _narrow = _inner.similarity_top_k
                _inner.similarity_top_k = min(WIDE_VECTOR_PASS_MAX, candidate_top_k * WIDE_VECTOR_PASS_FACTOR)
                try:
                    _more = vector_scores.retrieve(query_bundle)
                finally:
                    _inner.similarity_top_k = _narrow
                if _filter_pairs:
                    _more = [n for n in _more if _passes(n)]
                _floor = min((r["score"] or 0.0 for r in results), default=0.0)
                _added = []
                for n in _more:
                    r = _as_result(n)
                    if r["node_id"] not in _fetched:
                        # Below the fused candidates: its score is a raw cosine,
                        # not comparable with theirs.
                        r["score"] = _floor
                        _added.append(r)
                if _added:
                    _before = len(results)
                    results = deduplicate_chunks(results + _added)
                    trace["wide_vector_pass"] = {"fetched": len(_more), "added": len(results) - _before}
            except Exception as e:
                logger.debug("Wider vector pass skipped: %s", e)

        # Cross-encoder rerank: re-score query+passage together, which the bi-encoder
        # and BM25 legs cannot do. When it runs, its order is final. Never raises; if it
        # did not run, the trace says why.
        try:
            from backend.utils.reranker import rerank as _ce_rerank
            if prof_params.get("rerank") is False:
                _ce_info = {"applied": False, "reason": f"disabled by profile '{prof_params.get('profile')}'"}
            elif not rerank_on:
                _ce_info = {"applied": False, "reason": "disabled by experiment"}
            else:
                results, _ce_info = _ce_rerank(query if isinstance(query, str) else "", results)
            trace["rerank"] = _ce_info
            if not _ce_info.get("applied") and _ce_info.get("reason") and len(results) >= 2:
                reason = _ce_info["reason"]
                # "disabled" and "too few candidates" are configuration, not failure.
                if not reason.startswith("disabled") and not reason.startswith("fewer than"):
                    trace["degraded"] = True
                    trace["degraded_reason"] = f"cross-encoder rerank unavailable ({reason})"
        except Exception as e:
            trace["rerank"] = {"applied": False, "reason": f"import failed: {e}"}

        # CPU-only MMR (relevance x diversity), only when the cross-encoder did not order
        # the candidates; see _mmr_rerank. Env var is the operator's master allow; the
        # tunable param decides per query (rerank_on).
        _ce_ordered = bool((trace.get("rerank") or {}).get("applied"))
        if (not _ce_ordered
                and os.environ.get("GUAARDVARK_RERANK_ENABLED", "true").lower() == "true"
                and rerank_on):
            results = _mmr_rerank(results)
            trace["mmr_applied"] = True

        if not _ce_ordered and isinstance(query, str):
            # The shared-word check reads the vector table; the file-backed
            # store has none, and there passages stay unjudged.
            _table = None
            if _vector_backend() == "pgvector" and not _vs_fallback:
                _table = getattr(bm25_retriever, "table", None)
                if _table is None:
                    try:
                        _table = resolve_existing_vector_table(_store_scope(project_id), profile)
                    except Exception:
                        _table = None
            _judge_by_vector_score(results, query, _table, trace)

        # Expand results with cross-file dependency context
        try:
            from backend.utils.context_expander import expand_with_dependencies
            # Same scope as the retrieval: the expander reads the Document table
            # by path, which the metadata filters above never touch.
            results = expand_with_dependencies(results, project_id=project_id)
        except Exception as e:
            logger.debug(f"Context expansion skipped: {e}")

        # context_window_chunks: how many chunks the CALLER receives, distinct
        # from top_k (candidate pool fed to dedup/rerank). Only applies when the
        # caller didn't pass an explicit max_chunks cap of its own. The default
        # of 3 preserves chat's pre-layer behavior (it used to pass max_chunks=3).
        if max_chunks is None:
            cwc = overlay.get("context_window_chunks",
                              prof_params.get("context_window_chunks", 3))
            results = results[:cwc]
        elif _widened:
            # The pool was widened for filtering/reranking; honour the requested count.
            results = results[:effective_top_k]

        # Fallback: if project-scoped search returned 0 results, retry with global
        # scope. OFF by default, because Project belongs to Client: widening a
        # project-scoped question to the whole index answers it from another
        # client's documents. "Some answer beats none" is the wrong trade when the
        # answer is someone else's data, and nothing in the result marks it as
        # out-of-scope. Set GUAARDVARK_RAG_GLOBAL_FALLBACK=true for a single-tenant
        # install where the wider search is genuinely wanted.
        _global_fallback = os.environ.get(
            "GUAARDVARK_RAG_GLOBAL_FALLBACK", "false").lower() == "true"
        if not results and project_id is not None and not _global_fallback:
            trace["project_scope"] = "project_only"
            trace["fallback_suppressed"] = True
        if not results and project_id is not None and _global_fallback:
            logger.info(f"search_with_llamaindex: No project-scoped results, falling back to global search")
            _fb = search_with_llamaindex(
                query, max_chunks=max_chunks, project_id=None,
                filters=filters, with_trace=True,
            )
            _fb_trace = _fb["trace"]
            _fb_trace["project_scope"] = "global_fallback"
            _fb_trace["fallback_from_project"] = str(project_id)
            _fb_trace["degraded"] = True
            _fb_trace["degraded_reason"] = (
                f"no results in project {project_id}; these passages come from "
                f"OUTSIDE that project and may belong to another client"
            )
            return {"results": _fb["results"], "trace": _fb_trace} if with_trace else _fb["results"]

        return _out(results)

    except Exception as e:
        err_msg = str(e)
        if "not aligned" in err_msg or "dim 0" in err_msg or ("4096" in err_msg and "384" in err_msg):
            logger.warning(
                "search_with_llamaindex failed: Vector index was built with a different embedding model. "
                "Please use Settings to reset/rebuild the index and re-upload documents. Details: %s",
                err_msg[:200],
            )
        else:
            logger.error(f"search_with_llamaindex failed: {e}", exc_info=True)
        trace["error"] = err_msg[:200]
        trace["degraded"] = True
        trace["degraded_reason"] = "retrieval raised; empty result set"
        return _out([])




def purge_nodes_by_metadata(filters: Dict[str, Any], profile: Optional[str] = None,
                            project_id=None) -> int:
    """Remove nodes whose metadata matches every key/value in `filters`.

    `purge_document_vectors` keys off a document id, which only exists for content
    that came from a file. Text indexed directly -- a repository summary, a client
    profile, an extracted relationship -- has no document row, so re-running its
    producer used to leave the previous version in the index next to the new one.
    That is worse than stale storage: the old summary is still retrievable, still
    scores well, and now competes with the current one at query time.

    Callers pass the metadata keys that identify their content (see
    `add_text_to_index(replace_where=...)`), and this removes the previous copy.

    `project_id` must name the same scope the caller is writing into. It was
    hardcoded to None here, which is invisible while only the global table
    exists and silently wrong the moment one does not: the delete would run
    against the global table, match nothing, report 0, and the caller would
    append a second copy into its own project table believing it had replaced
    the first.
    """
    if not filters:
        return 0
    table = resolve_existing_vector_table(_store_scope(project_id), profile)
    if not table:
        return 0
    clauses, params = [], []
    for key, value in filters.items():
        clauses.append("metadata_->>%s = %s")
        params.extend([str(key), str(value)])
    sql = f'DELETE FROM "data_{table}" WHERE ' + " AND ".join(clauses)
    try:
        conn = _pg_connect()
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.rowcount or 0
        finally:
            conn.close()
    except Exception as e:
        logger.warning("Could not purge nodes by metadata %s: %s", filters, e)
        return 0


def add_file_to_index_by_id(file_path: str, document_id) -> bool:
    """Run the full ingest pipeline for a file, given only a document id.

    The Celery ingest path is written to avoid Flask, so it cannot hold the ORM
    object `add_file_to_index` needs. Rather than skip the pipeline it called
    `add_text_to_index` with the file read as UTF-8 -- which means a PDF or DOCX
    arrived as mojibake, markdown was never sectioned, and nothing purged the
    previous vectors, so re-indexing appended a second copy instead of replacing
    it. The UI dispatches to that path, so every improvement made to
    `add_file_to_index` was invisible to the people actually using the product.

    This bridges the two: open a context, load the row, run the real pipeline.
    """
    try:
        from backend.app import get_or_create_app
        app = get_or_create_app()
    except Exception as e:
        logger.warning("Cannot reach an app context to index document %s: %s", document_id, e)
        return False

    with app.app_context():
        from backend.models import db, Document as DBDocument
        try:
            doc = db.session.get(DBDocument, int(document_id))
        except Exception as e:
            logger.warning("Could not load document %s: %s", document_id, e)
            return False
        if doc is None:
            logger.warning("No document row %s to index", document_id)
            return False
        result = add_file_to_index(file_path, doc)
        return result if result == STORED_ON_DEMAND else bool(result)


def add_text_to_index(text: str, metadata: Dict[str, Any], project_id: Optional[str] = None,
                      replace_where: Optional[List[str]] = None) -> Optional[bool]:
    """Add text to the vector index.

    `replace_where` names the metadata keys that identify this content, e.g.
    ["source", "folder_id"]. Nodes matching those values are removed first, so
    re-running a producer replaces its previous output instead of leaving a rival
    copy behind. Without it, re-analysing a repository left the old architectural
    summary in the index, still retrievable and still competing with the new one.
    Omitted, behavior is unchanged and the text is simply appended.

    Returns: True = indexed; False = a real failure (no index / exception);
    None = nothing to index (content produced no chunkable text — a benign skip,
    not an error). None stays falsy so existing truthiness checks are unchanged,
    but callers that care can distinguish empty (None) from failed (False).
    """
    global index, storage_context

    # Same rule as add_file_to_index: nothing is replaced or written while the
    # persisted store is not in use.
    if index is None or vector_store_fallback_reason():
        get_or_create_index(project_id)
    _fallback = vector_store_fallback_reason()
    if _fallback:
        logger.error("add_text_to_index: not writing; the persisted vector store is not in use (%s)", _fallback)
        return False

    _identity = None
    try:
        if replace_where:
            # Not every caller passes a plain dict -- metadata_indexing_service builds a
            # small object with attributes -- so read defensively rather than assume.
            def _meta_get(key):
                if isinstance(metadata, dict):
                    return metadata.get(key)
                return getattr(metadata, key, None)

            _identity = {k: _meta_get(k) for k in replace_where if _meta_get(k) is not None}
            if _identity:
                # Same scope this call is about to write into, or the purge and
                # the insert address different tables.
                _removed = purge_nodes_by_metadata(_identity, project_id=project_id)
                if _removed:
                    logger.info("Replaced %d previously indexed node(s) for %s",
                                _removed, _identity)
        # Ensure project_id is stored in document metadata for retrieval filtering
        if project_id and 'project_id' not in metadata:
            metadata['project_id'] = str(project_id)

        local_index = index
        if local_index is None:
            logger.warning("add_text_to_index: Index not available, attempting to load...")
            get_or_create_index(project_id)
            local_index = index

        if local_index is None:
            logger.error("add_text_to_index: Failed to load index")
            return False

        _lazy_load_llamaindex()

        document = LlamaDocument(text=text, metadata=metadata)
        
        from backend.utils.enhanced_rag_chunking import get_shared_chunker
        rag_chunker = get_shared_chunker()

        nodes = rag_chunker.chunk_documents([document], strategy_name='auto')
        
        with _index_operation_lock:
            if not nodes or len(nodes) == 0:
                logger.warning("add_text_to_index: content produced no nodes — nothing to index")
                return None  # empty, not a failure
            
            valid_nodes = []
            for node in nodes:
                if hasattr(node, 'text') and node.text and hasattr(node, 'metadata'):
                    valid_nodes.append(node)
                else:
                    logger.warning(f"BUG FIX 3: Skipping invalid node: {type(node)}")
            
            if not valid_nodes:
                logger.warning("add_text_to_index: all nodes were empty/invalid — nothing to index")
                return None  # empty content, not a failure

            local_index.insert_nodes(valid_nodes)
            _ensure_indexes_after_write(project_id)
            _record_index_embedding_model(project_id)  # stamp the model the index was built with
            _copy_text_record_to_profiles(valid_nodes, project_id,
                                          _identity if replace_where and _identity else None)

            with _persistence_lock:
                persist_dir = getattr(storage_context, "persist_dir", None)
                if not persist_dir:
                    from backend.config import INDEX_ROOT
                    persist_dir = INDEX_ROOT
                if persist_dir and ("/storage" in persist_dir or "\\storage" in persist_dir or persist_dir.endswith("/storage") or persist_dir.endswith("\\storage")):
                    from backend.config import INDEX_ROOT
                    persist_dir = INDEX_ROOT
                    logger.warning(f"Prevented use of legacy storage folder, using {persist_dir} instead")
                _safe_persist(storage_context, persist_dir)

        logger.info(f"add_text_to_index: Successfully added text with {len(nodes)} nodes")

        # Notify autoresearch that corpus has changed
        try:
            from backend.celery_app import celery as _celery
            _celery.send_task("autoresearch.on_index_complete")
        except Exception:
            pass  # autoresearch is optional

        return True

    except Exception as e:
        logger.error(f"add_text_to_index failed: {e}", exc_info=True)
        return False

    finally:
        if 'nodes' in locals():
            del nodes
        if 'valid_nodes' in locals():
            del valid_nodes
        if 'document' in locals():
            del document
        _maybe_collect()



def _md_supports(file_extension: str) -> bool:
    try:
        from backend.utils.markdown_sections import supports
        return supports(file_extension)
    except Exception:
        return False


def _md_load(file_path: str, filename: str, doc_cls):
    try:
        from backend.utils.markdown_sections import load_documents
        return load_documents(file_path, filename, doc_cls)
    except Exception as e:
        logger.warning("Markdown loader unavailable for %s: %s", filename, e)
        return None


def _docling_supports(file_extension: str) -> bool:
    try:
        from backend.utils.docling_loader import supports
        return supports(file_extension)
    except Exception:
        return False


def _docling_load(file_path: str, filename: str, doc_cls):
    try:
        from backend.utils.docling_loader import load_documents
        return load_documents(file_path, filename, doc_cls)
    except Exception as e:
        logger.warning("Docling loader unavailable for %s: %s", filename, e)
        return None


def _ocr_scanned_pdf(file_path: str, filename: str, doc_cls):
    try:
        from backend.utils.page_ocr import load_scanned_pdf
        return load_scanned_pdf(file_path, filename, doc_cls)
    except Exception as e:
        logger.warning("OCR unavailable for %s: %s", filename, e)
        return None


# Files the code loader branch below chunks as source (it maps each to a CodeSplitter language).
_CODE_LOADER_EXTENSIONS = frozenset({'.py', '.js', '.jsx', '.ts', '.tsx', '.html', '.htm', '.css', '.php', '.java', '.c', '.cpp', '.h', '.hpp', '.go', '.rs', '.rb', '.sql', '.json', '.xml', '.yml', '.yaml'})


# Why add_file_to_index found nothing to index, by document id, for callers
# that record the failure on the document.
_NO_CONTENT_REASONS: Dict[str, str] = {}


def no_content_reason(document_id) -> Optional[str]:
    """Why the last add_file_to_index of this document had nothing to index,
    or None when it did not stop for that reason."""
    return _NO_CONTENT_REASONS.get(str(document_id))


# The text the loaders put in a document they could read nothing from
# ("Image file: x.png (no text content extracted)", get_documents_from_file and
# file_processor_adapter). It says why there is nothing; it is not content, and
# embedded it would answer searches as the file's text.
_PLACEHOLDER_TEXT = re.compile(
    r"^(?:Image |Excel |Code )?[Ff]ile: .+ \(no text content (?:extracted|detected through OCR)\)$")


def is_placeholder_document(doc) -> bool:
    """True for a loader's stand-in for a file it read no text from."""
    meta = getattr(doc, "metadata", None) or {}
    if meta.get("no_text_extracted"):
        return True
    return bool(_PLACEHOLDER_TEXT.match((getattr(doc, "text", None) or "").strip()))


def _placeholder_reason(docs, filename) -> str:
    """Why nothing could be read, from what the loaders recorded."""
    for d in docs:
        meta = getattr(d, "metadata", None) or {}
        why = meta.get("extraction_error") or meta.get("processing_error")
        if why:
            return f"nothing to index: no text could be read from {filename} ({why})"
    return f"nothing to index: no text could be read from {filename}"


def _fail_ingest(progress_system, db_document, process_id, reason: str) -> bool:
    """Record why this ingest failed (index_document_task writes it on the
    document) and report the failure. The document's previous vectors stay."""
    _NO_CONTENT_REASONS[str(db_document.id)] = reason
    logger.error("Indexing %s failed: %s", getattr(db_document, "filename", db_document.id), reason)
    try:
        progress_system.error_process(process_id, reason)
    except Exception:  # noqa: BLE001 - the failure is already recorded
        pass
    return False


def get_documents_from_file(file_path: str, client: Optional[str] = None, upload_date: Optional[str] = None) -> List[LlamaDocument]:
    documents: List[LlamaDocument] = []
    try:
        file_extension = os.path.splitext(file_path)[1].lower()
        filename = os.path.basename(file_path)
        path_obj = Path(file_path)
        logger.info(f"Processing file: {filename} Extension: {file_extension}")

        if not path_obj.exists():
            logger.error(f"File not found at path: {file_path}")
            return []
        if not path_obj.is_file():
            logger.error(f"Path is not a file: {file_path}")
            return []

        # A PDF that is scanned images throughout has no text for any reader
        # below, and nothing for the layout models to work on. It is read by
        # OCR, whether or not the Docling models are installed.
        if file_extension == ".pdf":
            _ocr_docs = _ocr_scanned_pdf(str(path_obj), filename, LlamaDocument)
            if _ocr_docs:
                for _d in _ocr_docs:
                    _d.metadata.setdefault("client", client)
                    _d.metadata.setdefault("upload_date", upload_date)
                return _ocr_docs

        # Docling runs ahead of EnhancedFileProcessor for the layout-bearing formats.
        # The adapter also claims .pdf/.docx, but it returns flat text; Docling returns
        # reading order, section headers and page provenance, which is what makes a
        # retrieved chunk citable. It returns None when it cannot help, so the adapter
        # and the legacy readers below remain the fallback chain.
        if _docling_supports(file_extension):
            _dl_docs = _docling_load(str(path_obj), filename, LlamaDocument)
            if _dl_docs:
                for _d in _dl_docs:
                    _d.metadata.setdefault("client", client)
                    _d.metadata.setdefault("upload_date", upload_date)
                logger.info("Docling handled %s (%d page docs)", filename, len(_dl_docs))
                return _dl_docs

        # Markdown: split on headings so each section carries a breadcrumb. Previously
        # .md fell all the way through to SimpleDirectoryReader as one flat blob.
        if _md_supports(file_extension):
            _md_docs = _md_load(str(path_obj), filename, LlamaDocument)
            if _md_docs:
                for _d in _md_docs:
                    _d.metadata.setdefault("client", client)
                    _d.metadata.setdefault("upload_date", upload_date)
                return _md_docs

        # A sitemap is a list of URLs, one document each. Ahead of the enhanced
        # processor, whose XML reader would flatten it into one run of text.
        if file_extension == ".xml" and parse_sitemap:
            from backend.utils.xml_sitemap_handler import is_sitemap
            if is_sitemap(str(path_obj)):
                _sm_docs = parse_sitemap(str(path_obj))
                for _d in _sm_docs:
                    _d.metadata["file_path"] = str(path_obj)
                    _d.metadata.setdefault("client", client)
                    _d.metadata.setdefault("upload_date", upload_date)
                logger.info("Sitemap %s: %d URL(s)", filename, len(_sm_docs))
                return _sm_docs

        try:
            from backend.utils.file_processor_adapter import (
                process_file_to_llamaindex,
                is_enhanced_processing_available
            )
            
            if is_enhanced_processing_available(file_path):
                logger.info(f"Using EnhancedFileProcessor for: {filename}")
                enhanced_docs = process_file_to_llamaindex(
                    file_path=file_path,
                    client=client,
                    upload_date=upload_date
                )
                
                if enhanced_docs:
                    logger.info(f"EnhancedFileProcessor successfully processed {filename}: {len(enhanced_docs)} document(s)")
                    return enhanced_docs
                else:
                    logger.info(f"EnhancedFileProcessor returned no documents for {filename}, falling back to legacy processing")
            else:
                logger.debug(f"EnhancedFileProcessor does not support {filename}, using legacy processing")
                
        except ImportError as ie:
            logger.debug(f"EnhancedFileProcessor not available: {ie}, using legacy processing")
        except Exception as e:
            logger.warning(f"EnhancedFileProcessor failed for {filename}: {e}, falling back to legacy processing")

        image_extensions = {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp', '.svg'}
        if file_extension in image_extensions:
            try:
                from backend.services.image_content_service import extract_text_from_image
                logger.info(f"Processing image file: {filename}")
                
                extraction_result = extract_text_from_image(file_path)
                
                if extraction_result.get('success'):
                    text_content = extraction_result.get('text_content', '')
                    
                    metadata = {
                        "source_filename": filename,
                        "file_path": str(path_obj),
                        "file_type": "image",
                        "file_extension": file_extension,
                        "extraction_method": "vision_model_ocr",
                        "vision_model_used": extraction_result.get('model_used'),
                        "extraction_confidence": extraction_result.get('confidence', 0.0),
                        "client": client,
                        "upload_date": upload_date
                    }
                    
                    if not text_content:
                        text_content = f"Image file: {filename} (no text content detected through OCR)"
                        metadata["content_type"] = "image_no_text"
                    else:
                        metadata["content_type"] = "image_with_text"
                        metadata["extracted_text_length"] = len(text_content)
                    
                    document = LlamaDocument(text=text_content, metadata=metadata)
                    documents.append(document)
                    
                    logger.info(f"Successfully processed image {filename}: extracted {len(text_content)} characters")
                else:
                    # The reason goes in metadata only; in the text it would be
                    # chunked, embedded and retrieved as the image's content.
                    error_msg = extraction_result.get('error') or 'Unknown error'
                    text_content = f"Image file: {filename} (no text content extracted)"

                    metadata = {
                        "source_filename": filename,
                        "file_path": str(path_obj),
                        "file_type": "image",
                        "file_extension": file_extension,
                        "extraction_method": "vision_model_ocr",
                        "extraction_error": error_msg,
                        "content_type": "image_extraction_failed",
                        "client": client,
                        "upload_date": upload_date
                    }
                    
                    document = LlamaDocument(text=text_content, metadata=metadata)
                    documents.append(document)
                    
                    logger.warning(f"Image extraction failed for {filename}: {error_msg}")
                    
            except ImportError:
                logger.warning(f"Image content service not available for {filename}, falling back to SimpleDirectoryReader")
            except Exception as e:
                logger.error(f"BUG FIX 8: Error processing image {filename}: {e}", exc_info=True)
                text_content = f"Image file: {filename} (no text content extracted)"
                metadata = {
                    "source_filename": filename,
                    "file_path": str(path_obj),
                    "file_type": "image",
                    "file_extension": file_extension,
                    "processing_error": str(e),
                    "content_type": "image_processing_error",
                    "client": client,
                    "upload_date": upload_date,
                    "error_type": "image_processing_failure"
                }
                try:
                    document = LlamaDocument(text=text_content, metadata=metadata)
                    documents.append(document)
                except Exception as doc_error:
                    logger.error(f"BUG FIX 8: Failed to create error document for {filename}: {doc_error}")

        elif file_extension in {'.xlsx', '.xls', '.xlsm', '.xlsb'}:
            try:
                from backend.services.excel_content_service import extract_excel_content
                logger.info(f"Processing Excel file: {filename}")
                
                extraction_result = extract_excel_content(file_path)
                
                if extraction_result.get('success'):
                    text_content = extraction_result.get('text_content', '')
                    excel_metadata = extraction_result.get('metadata')
                    structured_data = extraction_result.get('structured_data', {})
                    
                    metadata = {
                        "source_filename": filename,
                        "file_path": str(path_obj),
                        "file_type": "excel",
                        "file_extension": file_extension,
                        "extraction_method": "pandas_excel_processing",
                        "client": client,
                        "upload_date": upload_date
                    }
                    
                    if excel_metadata:
                        metadata.update({
                            "total_sheets": getattr(excel_metadata, 'total_sheets', 0),
                            "total_rows": getattr(excel_metadata, 'total_rows', 0),
                            "total_columns": getattr(excel_metadata, 'total_columns', 0),
                            "has_formulas": getattr(excel_metadata, 'has_formulas', False),
                            "file_format": getattr(excel_metadata, 'file_format', file_extension.replace('.', '')),
                            "worksheets": [ws.name for ws in getattr(excel_metadata, 'worksheets', [])],
                            "content_type": "excel_with_data"
                        })
                    
                    processing_info = extraction_result.get('processing_info', {})
                    metadata.update({
                        "pandas_used": processing_info.get('pandas_used', False),
                        "openpyxl_used": processing_info.get('openpyxl_used', False),
                        "advanced_features": processing_info.get('advanced_features', False)
                    })
                    
                    if not text_content:
                        text_content = f"Excel file: {filename} (no readable content found)"
                        metadata["content_type"] = "excel_no_content"
                    else:
                        metadata["extracted_text_length"] = len(text_content)
                        metadata["structured_data_available"] = bool(structured_data)
                    
                    document = LlamaDocument(text=text_content, metadata=metadata)
                    documents.append(document)
                    
                    logger.info(f"Successfully processed Excel file {filename}: {len(text_content)} characters from {metadata.get('total_sheets', 0)} sheets")
                    
                else:
                    # The reason goes in metadata only; in the text it would be
                    # chunked, embedded and retrieved as the workbook's content.
                    error_msg = extraction_result.get('error') or 'Unknown error'
                    text_content = f"Excel file: {filename} (no text content extracted)"
                    
                    metadata = {
                        "source_filename": filename,
                        "file_path": str(path_obj),
                        "file_type": "excel",
                        "file_extension": file_extension,
                        "extraction_method": "pandas_excel_processing",
                        "extraction_error": error_msg,
                        "content_type": "excel_extraction_failed",
                        "client": client,
                        "upload_date": upload_date
                    }
                    
                    document = LlamaDocument(text=text_content, metadata=metadata)
                    documents.append(document)
                    
                    logger.warning(f"Excel extraction failed for {filename}: {error_msg}")
                    
            except ImportError:
                logger.warning(f"Excel content service not available for {filename}, falling back to SimpleDirectoryReader")
            except Exception as e:
                logger.error(f"BUG FIX 9: Error processing Excel file {filename}: {e}", exc_info=True)
                text_content = f"Excel file: {filename} (no text content extracted)"
                metadata = {
                    "source_filename": filename,
                    "file_path": str(path_obj),
                    "file_type": "excel",
                    "file_extension": file_extension,
                    "processing_error": str(e),
                    "content_type": "excel_processing_error",
                    "client": client,
                    "upload_date": upload_date,
                    "error_type": "excel_processing_failure"
                }
                try:
                    document = LlamaDocument(text=text_content, metadata=metadata)
                    documents.append(document)
                except Exception as doc_error:
                    logger.error(f"BUG FIX 9: Failed to create error document for {filename}: {doc_error}")

        elif file_extension in _CODE_LOADER_EXTENSIONS:
            try:
                import hashlib
                logger.info(f"Processing code file: {filename}")

                with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                    code_content = f.read()

                language_map = {
                    '.py': 'python',
                    '.js': 'javascript',
                    '.jsx': 'jsx',
                    '.ts': 'typescript',
                    '.tsx': 'tsx',
                    '.html': 'html',
                    '.htm': 'html',
                    '.css': 'css',
                    '.php': 'php',
                    '.java': 'java',
                    '.c': 'c',
                    '.cpp': 'cpp',
                    '.h': 'c',
                    '.hpp': 'cpp',
                    '.go': 'go',
                    '.rs': 'rust',
                    '.rb': 'ruby',
                    '.sql': 'sql',
                    '.json': 'json',
                    '.xml': 'xml',
                    '.yml': 'yaml',
                    '.yaml': 'yaml'
                }

                programming_language = language_map.get(file_extension, 'text')

                metadata = {
                    "source_filename": filename,
                    "file_path": str(path_obj),
                    "file_type": "code",
                    "file_extension": file_extension,
                    "programming_language": programming_language,
                    "file_size_chars": len(code_content),
                    "file_size_bytes": path_obj.stat().st_size,
                    "content_type": "code",
                    "extraction_method": "direct_file_read",
                    "processing_mode": "code_preserving",
                    "client": client,
                    "upload_date": upload_date
                }

                document = LlamaDocument(
                    text=code_content,
                    metadata=metadata,
                    doc_id=f"{filename}_{hashlib.md5(str(path_obj).encode()).hexdigest()[:8]}"
                )
                documents.append(document)

                logger.info(f"Successfully processed code file: {filename} ({len(code_content):,} chars, {programming_language})")

            except Exception as e:
                logger.error(f"BUG FIX 10: Failed to process code file {filename}: {e}", exc_info=True)
                error_content = f"Code file: {filename} (no text content extracted)"
                metadata = {
                    "source_filename": filename,
                    "file_path": str(path_obj),
                    "file_type": "code",
                    "file_extension": file_extension,
                    "processing_error": str(e),
                    "content_type": "code_processing_error",
                    "client": client,
                    "upload_date": upload_date,
                    "error_type": "code_processing_failure"
                }
                try:
                    document = LlamaDocument(text=error_content, metadata=metadata)
                    documents.append(document)
                except Exception as doc_error:
                    logger.error(f"BUG FIX 10: Failed to create error document for {filename}: {doc_error}")

        elif file_extension == ".csv" and parse_csv_rows:
            documents = parse_csv_rows(str(path_obj), client=client, upload_date=upload_date)
        elif file_extension == ".xml" and parse_sitemap:
            documents = parse_sitemap(str(path_obj))
        elif file_extension == ".pdf" and _docling_supports(file_extension):
            # Docling first: recovers reading order, section headers and per-item page
            # provenance. Returns None (not an exception) when it cannot help, so the
            # file is reported below as one no reader could open.
            _dl = _docling_load(str(path_obj), filename, LlamaDocument)
            if _dl:
                documents.extend(_dl)

        elif file_extension in (".docx", ".pptx") and _docling_supports(file_extension):
            _dl = _docling_load(str(path_obj), filename, LlamaDocument)
            if _dl:
                documents.extend(_dl)

        if not documents and SimpleDirectoryReader:
            logger.info(
                f"Using SimpleDirectoryReader as fallback/default for: {filename}"
            )
            try:

                def file_metadata_func(fn: str) -> dict:
                    return {
                        "source_filename": os.path.basename(fn),
                        "file_path": fn,
                        "parsed_by": "SimpleDirectoryReader",
                    }

                if (file_extension not in [".csv", ".xml"] and
                    file_extension not in image_extensions and
                    file_extension not in {'.xlsx', '.xls', '.xlsm', '.xlsb'} and
                    file_extension not in _CODE_LOADER_EXTENSIONS):
                    # SimpleDirectoryReader decodes the bytes as text and drops
                    # what does not decode, so a binary file, or a document its
                    # own reader could not open, would index as noise.
                    if file_extension in PARSED_DOCUMENT_EXTENSIONS or looks_binary(path_obj):
                        logger.warning(
                            f"{filename} is binary and no reader could open it as "
                            f"'{file_extension or 'no extension'}'; nothing to index"
                        )
                    else:
                        reader = SimpleDirectoryReader(
                            input_files=[path_obj],
                            file_metadata=file_metadata_func,
                            errors="ignore",
                        )
                        documents.extend(reader.load_data())
                        logger.info(
                            f"Loaded {len(documents)} docs via SimpleDirectoryReader: {filename}"
                        )
                elif not documents:
                    logger.warning(
                        f"Specific parser for {file_extension} yielded no documents for {filename}, SimpleDirectoryReader not re-attempted under these conditions."
                    )
            except Exception as e:
                logger.error(
                    f"Failed default read using SimpleDirectoryReader for {filename}: {e}",
                    exc_info=True,
                )
                return []

    except Exception as e:
        logger.error(f"File processing setup failed for {filename}: {e}", exc_info=True)
        return []

    if not documents:
        logger.warning(f"No documents generated from {file_path}; could represent a file type unsupported by all available parsers.")

    for doc in documents:
        if doc.metadata is None:
            doc.metadata = {}
        doc.metadata["client"] = client
        doc.metadata["upload_date"] = upload_date
        doc.metadata["file_path"] = str(path_obj)

    return documents


def _store_code_on_demand(db_document: DBDocument) -> str:
    """A code file under code_retrieval=on_demand: drop any vectors it had and keep
    the row STORED; the code tools read it in place."""
    from backend.models import db

    try:
        purge_document_vectors(db_document.id, db_document.project_id)
    except Exception as e:  # noqa: BLE001 - stale vectors are a nuisance, not a failure
        logger.warning(f"Could not purge old vectors of code document {db_document.id}: {e}")
    try:
        meta = json.loads(db_document.file_metadata) if db_document.file_metadata else {}
    except (TypeError, ValueError):
        meta = {}
    if not isinstance(meta, dict):
        meta = {}
    meta["retrieval"] = "on_demand"
    db_document.file_metadata = json.dumps(meta)
    db_document.is_code_file = True
    db_document.index_status = "STORED"
    db_document.error_message = None
    db.session.commit()
    return STORED_ON_DEMAND


def code_chunk_nodes(documents: list, db_document, file_path: str, language: str):
    """AST chunks of a code file, as ingest makes them: (nodes, file_symbols, import_names)."""
    from backend.utils.code_chunker import CodeAwareChunker, bind_chunks_to_document
    from backend.utils.contextual_prepender import prepend_context_to_nodes
    code_chunker = CodeAwareChunker()
    # AST-aware chunking for code files
    logger.info(f"Using AST code chunker for {db_document.filename} (language: {language})")
    nodes = []
    for doc in documents:
        doc_nodes = code_chunker.chunk_code(doc.text, language, file_path)
        # Same ids and source link as prose chunks, so a re-index or a
        # delete finds these rows (purge_document_vectors).
        bind_chunks_to_document(doc_nodes, doc)
        # Carry over document-level metadata to each node
        for node in doc_nodes:
            node.metadata.update(doc.metadata or {})
            node.metadata["language"] = language
            node.metadata["content_type"] = "code"
            node.metadata["is_code_file"] = True
        nodes.extend(doc_nodes)

    # Extract symbols for the entire file
    from backend.utils.code_symbol_extractor import extract_symbols
    file_text = documents[0].text if documents else ""
    file_symbols = extract_symbols(file_text, language)

    # Attach per-file symbol summary to each node
    symbol_names = [s["name"] for s in file_symbols if s["type"] in ("function", "class", "method")]
    import_names = [s["name"] for s in file_symbols if s["type"] == "import"]

    for node in nodes:
        node.metadata["file_symbols"] = ",".join(symbol_names[:50])
        node.metadata["file_imports"] = ",".join(import_names[:50])

        # Try to identify which symbol this specific chunk belongs to
        chunk_text = node.metadata.get("original_text", node.text)
        for sym in file_symbols:
            if sym["type"] in ("function", "class", "method"):
                if (f"def {sym['name']}" in chunk_text or
                    f"function {sym['name']}" in chunk_text or
                    f"class {sym['name']}" in chunk_text or
                    f"func {sym['name']}" in chunk_text or
                    f"fn {sym['name']}" in chunk_text):
                    node.metadata["symbol_name"] = sym["name"]
                    node.metadata["symbol_type"] = sym["type"]
                    break

    # Determine repo name from folder hierarchy
    repo_name = None
    try:
        if db_document.folder and db_document.folder.is_repository:
            repo_name = db_document.folder.name
        elif db_document.folder and db_document.folder.parent and getattr(db_document.folder.parent, 'is_repository', False):
            repo_name = db_document.folder.parent.name
    except Exception:
        pass  # Folder relationship may not be loaded

    prepend_context_to_nodes(nodes, repo_name=repo_name)
    logger.info(f"AST code chunking produced {len(nodes)} nodes from {db_document.filename}")
    return nodes, file_symbols, import_names


def stamp_document_metadata(documents: list, db_document, file_path: str) -> None:
    """Stamp the registry's metadata and the stable id on parsed documents, as ingest does."""
    for doc in documents:
        if not doc.metadata:
            doc.metadata = {}
        
        doc.metadata.update({
            "source_filename": db_document.filename,
            "file_path": file_path,
            "document_id": str(db_document.id),
            "upload_date": db_document.uploaded_at.isoformat() if db_document.uploaded_at else None,
        })
        
        if db_document.project_id:
            doc.metadata["project_id"] = str(db_document.project_id)
            doc.metadata["project_id_str"] = str(db_document.project_id)
            if hasattr(db_document, 'project') and db_document.project:
                doc.metadata["project_name"] = db_document.project.name
        
        if db_document.tags:
            doc.metadata["tags"] = db_document.tags

        if db_document.notes:
            doc.metadata["notes"] = db_document.notes

        doc.id_ = f"doc_{db_document.id}_{hashlib.sha256((doc.text or '').encode('utf-8')).hexdigest()[:16]}"


def add_file_to_index(file_path: str, db_document: DBDocument, progress_callback=None) -> bool:
    if db_document is not None and reads_on_demand(file_path):
        return _store_code_on_demand(db_document)
    try:
        from flask import current_app
        flask_available = True
    except ImportError:
        flask_available = False
        current_app = None

    import gc
    import os
    import time

    global index, storage_context

    timings: Dict[str, float] = {}
    _embed_clock = _EmbedClock()

    _lazy_load_llamaindex()
    _lazy_load_optional_components()

    with _phase("index_init_ms", timings):
        get_or_create_index(db_document.project_id if db_document else None)

    if index is None or storage_context is None:
        logger.error(
            "Cannot add file: Index or Storage Context not properly initialized."
        )
        logger.error("Index service not ready for document indexing")
        return False

    # On the stand-in store, vectors would land in this process's memory, where
    # no search sees them and a restart loses them, and the purge below would
    # first delete the copy that search does use. Callers read the reason from
    # vector_store_fallback_reason() and leave the document to be indexed later.
    _fallback = vector_store_fallback_reason()
    if _fallback:
        logger.error(
            "Not indexing %s: the persisted vector store is not in use (%s)",
            getattr(db_document, "filename", file_path), _fallback,
        )
        return False

    if db_document is None:
        logger.error(f"Cannot add file: Missing DB document info for {file_path}.")
        return False

    file_size_bytes = os.path.getsize(file_path) if os.path.exists(file_path) else 0
    file_size_mb = file_size_bytes / (1024 * 1024)

    logger.info(f"Starting indexing process for: {file_path} (DB ID: {db_document.id}, Size: {file_size_mb:.2f}MB)")

    progress_system = get_unified_progress()
    process_id = progress_system.create_process(
        ProcessType.INDEXING,
        description=f"Indexing {db_document.filename}",
        additional_data={
            "filename": db_document.filename,
            "file_size_mb": file_size_mb,
            "document_id": db_document.id,
            "project_id": db_document.project_id if db_document.project_id else None
        }
    )

    if progress_callback:
        progress_callback(10, f"Starting indexing: {db_document.filename}")
    
    try:
        logger.info(f"Validating file {db_document.filename}")
        progress_system.update_process(process_id, 20, f"Validating file: {db_document.filename}")
        if progress_callback:
            progress_callback(20, f"Validating file: {db_document.filename}")

        if not os.path.exists(file_path):
            logger.error(f"File path does not exist: {file_path}")
            progress_system.error_process(process_id, f"File not found: {db_document.filename}")
            return False

        logger.info(f"Loading document {db_document.filename}")
        progress_system.update_process(process_id, 30, f"Loading document: {db_document.filename}")
        if progress_callback:
            progress_callback(30, f"Loading document: {db_document.filename}")
        
        _NO_CONTENT_REASONS.pop(str(db_document.id), None)
        try:
            with _phase("parse_ms", timings):
                documents = get_documents_from_file(
                    file_path=file_path,
                    client=db_document.project.client_ref.name if db_document.project and db_document.project.client_ref else None,
                    upload_date=db_document.uploaded_at.isoformat() if db_document.uploaded_at else None
                )

            # A file with bytes in it that yields no text would index as zero
            # nodes and read as indexed. A 0-byte file is left to the caller,
            # which stores it as an empty document. A loader's "(no text content
            # extracted)" stand-in is not text: it is dropped, and a file that
            # has only stand-ins fails with the loader's reason.
            placeholders = [d for d in (documents or []) if is_placeholder_document(d)]
            if placeholders:
                documents = [d for d in documents if not is_placeholder_document(d)]
            if not documents or (
                    file_size_bytes and not any((d.text or "").strip() for d in documents)):
                return _fail_ingest(progress_system, db_document, process_id,
                                    _placeholder_reason(placeholders, db_document.filename))
            
            logger.info(f"Loaded {len(documents)} document(s) from {file_path}")
            
        except Exception as e:
            logger.error(f"Error loading document {file_path}: {e}", exc_info=True)
            logger.error(f"Failed to load document: {str(e)}")
            try:
                progress_system.error_process(process_id, f"Could not read {db_document.filename}: {e}")
            except Exception:  # noqa: BLE001 - the failure is already logged
                pass
            return False
        
        logger.info(f"Processing text for {db_document.filename}")
        progress_system.update_process(process_id, 50, f"Processing text: {db_document.filename}")
        if progress_callback:
            progress_callback(50, f"Processing text: {db_document.filename}")
        
        stamp_document_metadata(documents, db_document, file_path)
        
        logger.info(f"Adding documents to index for {db_document.filename}")
        progress_system.update_process(process_id, 70, f"Adding to vector index: {db_document.filename}")
        if progress_callback:
            progress_callback(70, f"Adding to vector index: {db_document.filename}")
        
        try:
            # Determine if this is a code file and route to appropriate chunker
            from backend.utils.code_chunker import CodeAwareChunker

            language = CodeAwareChunker().get_language(db_document.filename)

            if language and documents:
                nodes, file_symbols, import_names = code_chunk_nodes(
                    documents, db_document, file_path, language)
            else:
                # Standard chunking for non-code files
                from backend.utils.enhanced_rag_chunking import get_shared_chunker
                rag_chunker = get_shared_chunker()
                chunk_errors: List[str] = []
                with _phase("chunk_ms", timings):
                    nodes = rag_chunker.chunk_documents(documents, strategy_name='auto',
                                                        errors=chunk_errors)
                logger.info(f"Enhanced RAG chunking produced {len(nodes)} nodes from {len(documents)} documents")
                # A part that could not be chunked would be missing from the index
                # while the document reads as indexed.
                if chunk_errors:
                    return _fail_ingest(progress_system, db_document, process_id, (
                        f"chunking failed for {len(chunk_errors)} of {len(documents)} part(s) "
                        f"of {db_document.filename}: {chunk_errors[0]}"))

                # Contextual Retrieval for prose, mirroring the code branch above: the
                # embedded text names its document, section and page, so a chunk lifted
                # out of the middle of a file still says where it came from. Raw text is
                # preserved in metadata["original_text"].
                try:
                    from backend.utils.contextual_prepender import prepend_context_to_document_nodes
                    _ctx_n = prepend_context_to_document_nodes(nodes)
                    logger.debug(f"Contextual prefix applied to {_ctx_n}/{len(nodes)} prose nodes")
                except Exception as e:
                    logger.warning(f"Document context prepending skipped: {e}")

                try:
                    stats = rag_chunker.get_chunking_stats()
                    logger.debug(f"Chunking stats: {stats}")
                except Exception:
                    pass

            logger.info(f"Generated {len(nodes)} nodes from {len(documents)} documents")

            # Nothing to insert is a failed ingest, not an empty success: the
            # document keeps its previous vectors and says why.
            if not nodes:
                return _fail_ingest(progress_system, db_document, process_id,
                                    f"nothing to index: {db_document.filename} produced no chunks")

            # Rows already in the table: the previous copy, removed only once the
            # new one is in (below), so a failed re-index leaves it searchable.
            _replace_before = vector_row_watermark(getattr(db_document, "project_id", None))
            if _replace_before is None and _vector_backend() == "pgvector":
                # The watermark could not be read, so the previous copy cannot be
                # told from the new one afterwards: remove it first, as before.
                purge_document_vectors(getattr(db_document, "id", None),
                                       getattr(db_document, "project_id", None))

            nodes = _split_oversized_nodes(nodes)

            # Collapse duplicate node ids before inserting. Node ids are derived from
            # (document, section, chunk text), so a document that genuinely repeats
            # content -- a code inventory full of ``` fences, say -- yields several
            # chunks with the SAME id. The vector store has no upsert, so each becomes
            # its own row, and one passage then occupies several of the caller's
            # result slots. Observed: one file at 1,638 rows for 796 distinct ids,
            # with a single id stored 11 times.
            _seen_ids, _deduped = set(), []
            for _n in nodes:
                _nid = getattr(_n, "node_id", None)
                if _nid is not None and _nid in _seen_ids:
                    continue
                if _nid is not None:
                    _seen_ids.add(_nid)
                _deduped.append(_n)
            if len(_deduped) != len(nodes):
                logger.debug("Collapsed %d duplicate node id(s) before insert",
                            len(nodes) - len(_deduped))
                nodes = _deduped

            with _index_operation_lock:
                _dispatcher = None
                try:
                    from llama_index.core.instrumentation import get_dispatcher
                    _dispatcher = get_dispatcher()
                    _dispatcher.add_event_handler(_embed_clock)
                except Exception:
                    pass
                _paths_before = _embedding_path_counts()
                try:
                    with _phase("reuse_ms", timings):
                        timings["embeddings_reused"] = _reuse_stored_embeddings(
                            nodes, getattr(db_document, "project_id", None))
                    with _phase("insert_ms", timings):
                        index.insert_nodes(nodes)
                    _ensure_indexes_after_write(getattr(db_document, "project_id", None))
                finally:
                    if _dispatcher is not None:
                        try:
                            _dispatcher.event_handlers.remove(_embed_clock)
                        except Exception:
                            pass
                _record_index_embedding_model(getattr(db_document, "project_id", None))  # stamp model
                _record_embedding_path(db_document, _paths_before, timings)

                # Replace, don't append: pgvector INSERTs rather than upserting by
                # node id, so the previous copy (rows up to the watermark) goes now
                # that the new one is in.
                try:
                    with _phase("purge_ms", timings):
                        if _replace_before is None and _vector_backend() == "pgvector":
                            _purged = PurgeResult(0)  # removed before the insert
                        else:
                            _purged = purge_document_vectors(getattr(db_document, "id", None),
                                                             getattr(db_document, "project_id", None),
                                                             up_to_row=_replace_before)
                    # A file-backed store overwrites nodes in place, so there is nothing
                    # to purge there. Anywhere else, a purge that did not run means the
                    # previous copy is still beside the new one.
                    if not _purged.ok and _purged.reason != "not_pgvector":
                        logger.warning(
                            "Purge of the previous copy did not run for document %s (%s); "
                            "it may remain in the index",
                            getattr(db_document, "id", None), _purged.reason,
                        )
                except Exception as _pe:
                    logger.warning("Purge of the previous copy skipped: %s", _pe)

                logger.info(f"Persisting index for {db_document.filename}")
                progress_system.update_process(process_id, 90, f"Persisting index: {db_document.filename}")
                if progress_callback:
                    progress_callback(90, f"Persisting index: {db_document.filename}")

                with _persistence_lock:
                    persist_dir = getattr(storage_context, "persist_dir", None)
                    if not persist_dir:
                        from backend.config import INDEX_ROOT
                        persist_dir = INDEX_ROOT
                    if persist_dir and ("storage" in persist_dir and (persist_dir.endswith("/storage") or persist_dir.endswith("\\storage"))):
                        from backend.config import INDEX_ROOT
                        persist_dir = INDEX_ROOT
                        logger.warning(f"Prevented use of legacy storage folder, using {persist_dir} instead")
                    with _phase("persist_ms", timings):
                        _safe_persist(storage_context, persist_dir)
            
            timings["embed_ms"] = round(_embed_clock.ms, 1)
            timings["embed_calls"] = _embed_clock.calls
            timings["vstore_ms"] = round(timings.get("insert_ms", 0.0) - _embed_clock.ms, 1)
            timings["nodes"] = len(nodes)
            timings["document_id"] = getattr(db_document, "id", None)
            timings["filename"] = getattr(db_document, "filename", None)
            _LAST_PHASE_TIMINGS.clear()
            _LAST_PHASE_TIMINGS.update({k: (round(v, 1) if isinstance(v, float) else v)
                                        for k, v in timings.items()})

            logger.info(f"Successfully indexed {file_path} with {len(nodes)} nodes")

            update_profile_projections(documents, db_document, nodes if language else None)

        except Exception as e:
            logger.error(f"Error adding document to index: {e}", exc_info=True)
            logger.error(f"Failed to add to index: {str(e)}")
            try:
                progress_system.error_process(process_id, f"Could not index {db_document.filename}: {e}")
            except Exception:  # noqa: BLE001 - the failure is already logged
                pass
            return False
        
        logger.info(f"Indexing complete for {db_document.filename}")

        logger.info(f"Indexing completed successfully with {len(nodes)} nodes")

        progress_system.complete_process(
            process_id,
            f"Indexed {db_document.filename}: {len(nodes)} nodes created",
            additional_data={
                "nodes_created": len(nodes),
                "filename": db_document.filename
            }
        )

        if progress_callback:
            progress_callback(100, f"Indexing complete: {len(nodes)} nodes created")

        # Store file-level symbol data in Document.file_metadata
        if language and 'file_symbols' in dir() and file_symbols:
            try:
                import json as _json
                existing_metadata = {}
                if db_document.file_metadata:
                    try:
                        existing_metadata = _json.loads(db_document.file_metadata)
                    except (ValueError, TypeError):
                        pass
                existing_metadata["symbols"] = file_symbols
                existing_metadata["language"] = language
                existing_metadata["imports"] = import_names if 'import_names' in dir() else []
                existing_metadata["ast_chunked"] = True
                existing_metadata["indexing_method"] = "code_intelligence_v1"
                db_document.file_metadata = _json.dumps(existing_metadata)
                db.session.commit()
                logger.info(f"Stored {len(file_symbols)} symbols in metadata for {db_document.filename}")
            except Exception as e:
                logger.warning(f"Failed to store symbol metadata: {e}")

        logger.info(f"Successfully indexed {db_document.filename}")

        # Notify autoresearch that corpus has changed
        try:
            from backend.celery_app import celery as _celery
            _celery.send_task("autoresearch.on_index_complete")
        except Exception:
            pass  # autoresearch is optional

        return True

    except Exception as e:
        logger.error(f"Unexpected error during indexing: {e}", exc_info=True)
        logger.error(f"Unexpected error during indexing: {str(e)}")

        progress_system.error_process(
            process_id,
            f"Indexing failed for {db_document.filename}: {str(e)[:100]}"
        )

        return False
    
    finally:
        try:
            logger.debug(f"Cleaning up memory for {file_path} (DB ID: {db_document.id})")
            
            if 'documents' in locals():
                documents.clear()
                del documents
                logger.debug("Cleaned up documents")
            
            if 'nodes' in locals():
                nodes.clear()
                logger.debug("Cleaned up nodes")
            
            if 'node_parser' in locals():
                node_parser = None
            
            _maybe_collect(file_size_mb)
                
            logger.debug("Memory cleanup completed")
        except Exception as cleanup_error:
            logger.warning(f"Memory cleanup failed: {cleanup_error}")


def _get_entity_metadata(db_document: DBDocument) -> Dict[str, Any]:
    metadata = {}
    
    fallback_metadata = {
        "content_type": "document",
        "entity_hierarchy": f"Document: {db_document.filename}",
        "entity_hierarchy_searchable": db_document.filename.lower(),
        "error_recovery": True
    }
    
    try:
        if not db or not db.session:
            logger.error(f"Database session unavailable for document {db_document.id}")
            return fallback_metadata
        
        if not db_document or not hasattr(db_document, 'id'):
            logger.error("Invalid document object provided to _get_entity_metadata")
            return fallback_metadata
            
        try:
            db.session.execute(db.text("SELECT 1"))
        except Exception as conn_error:
            logger.error(f"Database connection test failed for document {db_document.id}: {conn_error}")
            return fallback_metadata
        
        try:
            if db_document.project_id and hasattr(db_document, 'project'):
                if db_document.project is None:
                    logger.debug(f"Project relationship not loaded for document {db_document.id}, attempting to load")
                    try:
                        from backend.models import Project
                        project = db.session.query(Project).filter(
                            Project.id == db_document.project_id
                        ).first()
                        if project:
                            db_document.project = project
                    except Exception as project_load_error:
                        logger.warning(f"Failed to load project {db_document.project_id} for document {db_document.id}: {project_load_error}")
                        project = None
                else:
                    project = db_document.project
                
                if project:
                    try:
                        project_metadata = {}
                        
                        if hasattr(project, 'name') and project.name:
                            project_metadata["project_name"] = str(project.name)
                        if hasattr(project, 'description') and project.description:
                            project_metadata["project_description"] = str(project.description)
                        if hasattr(project, 'created_at') and project.created_at:
                            project_metadata["project_created_at"] = project.created_at.isoformat()
                        if hasattr(project, 'updated_at') and project.updated_at:
                            project_metadata["project_updated_at"] = project.updated_at.isoformat()
                        
                        metadata.update(project_metadata)
                        
                        try:
                            if hasattr(project, 'client_ref') and project.client_ref is not None:
                                client = project.client_ref
                                client_metadata = {}
                                
                                if hasattr(client, 'id') and client.id:
                                    client_metadata["client_id"] = str(client.id)
                                if hasattr(client, 'name') and client.name:
                                    client_metadata["client_name"] = str(client.name)
                                if hasattr(client, 'email') and client.email:
                                    client_metadata["client_email"] = str(client.email)
                                if hasattr(client, 'phone') and client.phone:
                                    client_metadata["client_phone"] = str(client.phone)
                                if hasattr(client, 'notes') and client.notes:
                                    client_metadata["client_notes"] = str(client.notes)
                                if hasattr(client, 'created_at') and client.created_at:
                                    client_metadata["client_created_at"] = client.created_at.isoformat()
                                if hasattr(client, 'updated_at') and client.updated_at:
                                    client_metadata["client_updated_at"] = client.updated_at.isoformat()
                                
                                metadata.update(client_metadata)
                                
                                try:
                                    client_searchable = [
                                        client.name or "",
                                        client.email or "",
                                        client.phone or "",
                                        client.notes or ""
                                    ]
                                    client_searchable_filtered = [item for item in client_searchable if item.strip()]
                                    if client_searchable_filtered:
                                        metadata["client_searchable_content"] = " ".join(client_searchable_filtered).lower()
                                except Exception as searchable_error:
                                    logger.warning(f"Error creating searchable client content for document {db_document.id}: {searchable_error}")
                                    
                            elif hasattr(project, 'client_id') and project.client_id:
                                try:
                                    from backend.models import Client
                                    client = db.session.query(Client).filter(
                                        Client.id == project.client_id
                                    ).first()
                                    if client:
                                        metadata["client_id"] = str(client.id)
                                        metadata["client_name"] = str(client.name or "")
                                        if client.email:
                                            metadata["client_email"] = str(client.email)
                                except Exception as client_load_error:
                                    logger.warning(f"Failed to load client {project.client_id} for document {db_document.id}: {client_load_error}")
                                    
                        except Exception as client_error:
                            logger.warning(f"Error accessing client information for document {db_document.id}: {client_error}")
                            
                    except Exception as project_attr_error:
                        logger.warning(f"Error accessing project attributes for document {db_document.id}: {project_attr_error}")
                        
        except Exception as project_error:
            logger.warning(f"Error processing project information for document {db_document.id}: {project_error}")
        
        try:
            if db_document.website_id and hasattr(db_document, 'website'):
                if db_document.website is None:
                    logger.debug(f"Website relationship not loaded for document {db_document.id}, attempting to load")
                    try:
                        from backend.models import Website
                        website = db.session.query(Website).filter(
                            Website.id == db_document.website_id
                        ).first()
                        if website:
                            db_document.website = website
                    except Exception as website_load_error:
                        logger.warning(f"Failed to load website {db_document.website_id} for document {db_document.id}: {website_load_error}")
                        website = None
                else:
                    website = db_document.website
                
                if website:
                    try:
                        website_metadata = {}
                        
                        if hasattr(website, 'id') and website.id:
                            website_metadata["website_id"] = str(website.id)
                        if hasattr(website, 'url') and website.url:
                            website_metadata["website_url"] = str(website.url)
                        if hasattr(website, 'sitemap') and website.sitemap:
                            website_metadata["website_sitemap"] = str(website.sitemap)
                        if hasattr(website, 'status') and website.status:
                            website_metadata["website_status"] = str(website.status)
                        if hasattr(website, 'last_crawled') and website.last_crawled:
                            website_metadata["website_last_crawled"] = website.last_crawled.isoformat()
                        if hasattr(website, 'created_at') and website.created_at:
                            website_metadata["website_created_at"] = website.created_at.isoformat()
                        if hasattr(website, 'updated_at') and website.updated_at:
                            website_metadata["website_updated_at"] = website.updated_at.isoformat()
                        
                        metadata.update(website_metadata)
                        
                        try:
                            if not metadata.get("client_id") and hasattr(website, 'client_ref') and website.client_ref:
                                client = website.client_ref
                                if hasattr(client, 'id') and client.id:
                                    metadata["client_id"] = str(client.id)
                                if hasattr(client, 'name') and client.name:
                                    metadata["client_name"] = str(client.name)
                                if hasattr(client, 'email') and client.email:
                                    metadata["client_email"] = str(client.email)
                                if hasattr(client, 'phone') and client.phone:
                                    metadata["client_phone"] = str(client.phone)
                                if hasattr(client, 'notes') and client.notes:
                                    metadata["client_notes"] = str(client.notes)
                                
                                try:
                                    client_searchable = [
                                        client.name or "",
                                        client.email or "",
                                        client.phone or "",
                                        client.notes or ""
                                    ]
                                    client_searchable_filtered = [item for item in client_searchable if item.strip()]
                                    if client_searchable_filtered:
                                        metadata["client_searchable_content"] = " ".join(client_searchable_filtered).lower()
                                except Exception as searchable_error:
                                    logger.warning(f"Error creating searchable client content from website for document {db_document.id}: {searchable_error}")
                                    
                        except Exception as website_client_error:
                            logger.warning(f"Error accessing client from website for document {db_document.id}: {website_client_error}")
                            
                    except Exception as website_attr_error:
                        logger.warning(f"Error accessing website attributes for document {db_document.id}: {website_attr_error}")
                        
        except Exception as website_error:
            logger.warning(f"Error processing website information for document {db_document.id}: {website_error}")
        
        try:
            if hasattr(db_document, 'type') and db_document.type:
                metadata["document_type"] = str(db_document.type)
        except Exception as type_error:
            logger.warning(f"Error accessing document type for document {db_document.id}: {type_error}")
        
        try:
            if hasattr(db_document, 'index_status'):
                metadata["document_index_status"] = str(db_document.index_status or "UNKNOWN")
        except Exception as status_error:
            logger.warning(f"Error accessing document index status for document {db_document.id}: {status_error}")
            metadata["document_index_status"] = "UNKNOWN"
        
        try:
            entity_hierarchy = []
            if metadata.get("client_name"):
                entity_hierarchy.append(f"Client: {metadata['client_name']}")
            if metadata.get("project_name"):
                entity_hierarchy.append(f"Project: {metadata['project_name']}")
            if metadata.get("website_url"):
                entity_hierarchy.append(f"Website: {metadata['website_url']}")
            
            doc_name = getattr(db_document, 'filename', 'Unknown Document')
            entity_hierarchy.append(f"Document: {doc_name}")
            
            metadata["entity_hierarchy"] = " > ".join(entity_hierarchy)
            metadata["entity_hierarchy_searchable"] = " ".join(entity_hierarchy).lower()
            
        except Exception as hierarchy_error:
            logger.warning(f"Error building entity hierarchy for document {db_document.id}: {hierarchy_error}")
            metadata["entity_hierarchy"] = f"Document: {db_document.filename}"
            metadata["entity_hierarchy_searchable"] = db_document.filename.lower()
        
        metadata["content_type"] = "document"
        
        logger.debug(f"Successfully extracted metadata for document {db_document.id}: {len(metadata)} fields")
        
        if not metadata or len(metadata) < 3:
            logger.warning(f"Metadata extraction resulted in insufficient data for document {db_document.id}, using fallback")
            return fallback_metadata
        
    except Exception as e:
        logger.error(f"Critical error extracting entity metadata for document {db_document.id}: {e}", exc_info=True)
        
        if metadata and len(metadata) > 0:
            final_metadata = {**fallback_metadata, **metadata}
            final_metadata["extraction_partial"] = True
            return final_metadata
        else:
            return fallback_metadata
    
    return metadata


def _is_valid_status_transition(current_status: str, new_status: str) -> bool:
    valid_transitions = {
        'INDEXING': ['COMPLETED', 'ERROR', 'FAILED'],
        'COMPLETED': ['INDEXING', 'ERROR'],
        'ERROR': ['INDEXING', 'COMPLETED'],
        'FAILED': ['INDEXING'],
        'PENDING': ['INDEXING', 'ERROR']
    }
    
    if current_status not in valid_transitions:
        return True
        
    return new_status in valid_transitions.get(current_status, [])

def _session_in_transaction() -> bool:
    """Whether the current DB session is already inside a transaction.

    SQLAlchemy 2.0's `scoped_session` does NOT proxy `in_transaction()` (only the
    real Session does), so `db.session.in_transaction()` raises AttributeError and
    used to abort every status update -> every HTTP-triggered index. Calling the
    scoped_session (`db.session()`) returns the real Session, which has it. Mirrors
    the guarded pattern in backend/utils/context_bridge.py.
    """
    try:
        sess = db.session() if callable(db.session) else db.session
        return bool(sess.in_transaction())
    except Exception:
        return False


def update_document_status(
    doc_id: int, status: str, error_message: Optional[str] = None
):
    if not DBDocument or not db:
        logger.error(
            "DB/Model unavailable for status update. Ensure models.py was imported correctly."
        )
        return

    logger.info(f"Updating status in DB for Doc ID {doc_id} -> '{status}'...")
    if error_message:
        logger.debug(
            f"  Associated Error Message for Doc ID {doc_id}: {error_message[:500]}"
        )

    max_retries = 3
    retry_count = 0
    
    while retry_count < max_retries:
        try:
            # Flask-SQLAlchemy auto-begins a transaction per request, so calling
            # session.begin() again would raise "A transaction is already begun".
            # Use a nested SAVEPOINT when we're already inside a transaction,
            # otherwise start a fresh one. Porting this was traced to the nested-
            # async / "Event loop is closed" errors we hit earlier — a SQLAlchemy
            # exception here can corrupt the httpx/anyio event loop downstream.
            if _session_in_transaction():
                ctx = db.session.begin_nested()
            else:
                ctx = db.session.begin()
            with ctx:
                doc = db.session.query(DBDocument).filter(
                    DBDocument.id == doc_id
                ).order_by(DBDocument.id).with_for_update(nowait=True).first()
                
                if doc:
                    logger.debug(
                        f"  Found Doc {doc_id}. Current status: '{doc.index_status}'. Updating... (attempt {retry_count + 1})"
                    )
                    
                    if not _is_valid_status_transition(doc.index_status, status):
                        logger.warning(
                            f"Invalid status transition for Doc {doc_id}: '{doc.index_status}' -> '{status}'"
                        )
                        return
                    
                    doc.index_status = status
                    doc.error_message = error_message
                    
                    current_time = datetime.datetime.now()
                    if status == "INDEXED":
                        doc.indexed_at = current_time
                        doc.error_message = None
                    elif status == "ERROR":
                        doc.indexed_at = None
                    elif status == "INDEXING":
                        if hasattr(doc, 'updated_at'):
                            doc.updated_at = current_time
                    
                    db.session.flush()
                    
                    logger.info(f"  Successfully updated status for Doc ID {doc_id} to '{status}'.")
                    return
                    
                else:
                    logger.warning(
                        f"  Doc ID {doc_id} not found in database for status update."
                    )
                    return  # No point retrying if document doesn't exist
                    
        except Exception as e:
            retry_count += 1
            
            error_str = str(e).lower()
            is_retryable = any(keyword in error_str for keyword in [
                'deadlock', 'lock timeout', 'serialization failure', 
                'concurrent update', 'integrity constraint'
            ])
            
            if is_retryable and retry_count < max_retries:
                import time
                wait_time = 0.05 * (2 ** (retry_count - 1))
                logger.warning(
                    f"Database conflict updating Doc ID {doc_id} (attempt {retry_count}/{max_retries}). "
                    f"Retrying in {wait_time:.3f}s... Error: {e}"
                )
                time.sleep(wait_time)
                
                try:
                    db.session.rollback()
                except Exception as rollback_error:
                    logger.error(f"Rollback failed during retry: {rollback_error}")
                    
                continue
            else:
                logger.error(
                    f"Failed database status update for Doc ID {doc_id} after {retry_count} attempts: {e}", 
                    exc_info=True
                )
                
                try:
                    logger.warning(
                        "  Rolling back database session due to status update error..."
                    )
                    db.session.rollback()
                    logger.info("  Rollback successful.")
                except Exception as rb_e:
                    logger.error(f"  Database rollback failed during error handling: {rb_e}")
                
                break


def get_index_for_project(project_id: Optional[str], base_dir: str):
    global index, storage_context
    
    try:
        logger.info(f"Getting index for project_id: {project_id}")
        
        from flask import has_app_context
        if not has_app_context():
            if index is not None and storage_context is not None:
                logger.info("Using global index (no app context)")
                return index, storage_context
            else:
                from backend.config import INDEX_ROOT, PROJECT_INDEX_MODE
                index_root = INDEX_ROOT
                persist_dir = index_root
                _initialize_index(persist_dir)
                return index, storage_context
        
        result = get_or_create_index(project_id)
        index = result[0] if isinstance(result, tuple) else result

        if index is None:
            logger.error(f"Failed to get/create index for project {project_id}")
            return None, None
            
        return index, storage_context
        
    except Exception as e:
        logger.error(f"Error getting index for project {project_id}: {e}", exc_info=True)
        return None, None


def is_indexing_paused() -> bool:
    """Runtime check for the user-facing 'Pause Indexing' toggle in Settings.
    When true, new indexing work (embedding/vectorization) should be skipped
    to reduce machine/GPU load. Pending documents stay PENDING.
    """
    try:
        from backend.models import SystemSetting
        # Use a fresh query to avoid stale sessions in Celery workers
        row = SystemSetting.query.get("indexing_paused")
        if row:
            val = str(getattr(row, "value", "") or "").strip().lower()
            return val in ("true", "1", "yes", "on")
        return False
    except Exception as e:
        # Never crash indexing path over a settings read
        logger.debug(f"is_indexing_paused check failed (non-fatal): {e}")
        return False


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.DEBUG,
        format="%(asctime)s - %(levelname)s - %(name)s - %(message)s",
    )
    logger.info("Running indexing_service.py standalone for testing.")
    pass
