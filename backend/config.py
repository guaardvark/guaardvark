import logging
import os
import tempfile
from pathlib import Path

try:
    from dotenv import load_dotenv
    _config_root = Path(__file__).resolve().parents[1]
    load_dotenv(_config_root / ".env", override=False)
except ImportError:
    pass

# The active profile fills in env defaults for anything .env left unset. It
# runs here, before the first flag below is read, because several services
# re-parse os.environ themselves at import. workstation sets nothing.
from backend.profiles import active_profile as _active_profile, apply_env as _apply_profile_env
_apply_profile_env(_active_profile())

_default_root = Path(__file__).resolve().parents[1]
_env_root = os.environ.get("GUAARDVARK_ROOT")
if _env_root:
    candidate = Path(_env_root)
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        if os.access(str(candidate), os.W_OK):
            GUAARDVARK_ROOT = candidate
        else:
            print(
                f"WARNING: GUAARDVARK_ROOT '{candidate}' is not writable. Using '{_default_root}'."
            )
            GUAARDVARK_ROOT = _default_root
    except Exception:
        print(
            f"WARNING: Failed to use GUAARDVARK_ROOT '{candidate}'. Using '{_default_root}'."
        )
        GUAARDVARK_ROOT = _default_root
else:
    GUAARDVARK_ROOT = _default_root
os.environ["GUAARDVARK_ROOT"] = str(GUAARDVARK_ROOT)
GUAARDVARK_MODE = os.environ.get("GUAARDVARK_MODE", "default")
GUAARDVARK_PROJECT_NAME = os.environ.get("GUAARDVARK_PROJECT_NAME", "Guaardvark")


def _resolve_path(env_var: str, default_relative: str) -> str:
    path = os.environ.get(env_var, default_relative)
    p = Path(path)
    if not p.is_absolute():
        p = GUAARDVARK_ROOT / p
    return str(p)


STORAGE_DIR = _resolve_path("GUAARDVARK_STORAGE_DIR", "data")
UPLOAD_DIR = _resolve_path("GUAARDVARK_UPLOAD_DIR", "data/uploads")
OUTPUT_DIR = _resolve_path("GUAARDVARK_OUTPUT_DIR", "data/outputs")
CACHE_DIR = _resolve_path("GUAARDVARK_CACHE_DIR", "data/cache")
LOG_DIR = _resolve_path("GUAARDVARK_LOG_DIR", "logs")
BACKUP_DIR = _resolve_path("GUAARDVARK_BACKUP_DIR", "backups")

# Video Generation / ComfyUI configuration
def _comfyui_default_url() -> str:
    """Effective ComfyUI URL from the plugin manifest.

    plugin.local.json (untracked per-install override) beats plugin.json,
    so a custom port — e.g. an external ComfyUI Desktop on 8000 — set once
    survives updates and drives every backend consumer. The host is localhost,
    matching the plugin manager's Running probe (see backend/utils/comfyui_url.py).
    """
    import json as _json
    for name in ("plugin.local.json", "plugin.json"):
        manifest = os.path.join(GUAARDVARK_ROOT, "plugins", "comfyui", name)
        try:
            with open(manifest, "r", encoding="utf-8") as f:
                port = int(_json.load(f).get("port"))
        except (OSError, ValueError, TypeError):
            continue
        return f"http://localhost:{port}"
    return "http://localhost:8188"

COMFYUI_URL = os.environ.get("GUAARDVARK_COMFYUI_URL") or _comfyui_default_url()
COMFYUI_DIR = os.environ.get("GUAARDVARK_COMFYUI_DIR", os.path.join(GUAARDVARK_ROOT, "plugins", "comfyui", "ComfyUI"))
COMFYUI_VENV = os.environ.get("GUAARDVARK_COMFYUI_VENV", os.path.join(GUAARDVARK_ROOT, "backend", "venv"))
COMFYUI_OUTPUT_DIR = os.environ.get("COMFYUI_OUTPUT_DIR", os.path.join(OUTPUT_DIR, "video"))
VIDEO_GENERATION_BACKEND = os.environ.get("GUAARDVARK_VIDEO_BACKEND", "auto")  # "comfyui" | "offline" | "auto"
COMFYUI_IDLE_TIMEOUT = int(os.environ.get("GUAARDVARK_COMFYUI_IDLE_TIMEOUT", "1800"))

# Google Indexing API (Search Console URL submission)
# Path to the service-account JSON key. Defaults inside the project; override
# with GOOGLE_INDEXING_KEY_PATH to point at an existing key elsewhere.
GOOGLE_INDEXING_KEY_PATH = _resolve_path(
    "GOOGLE_INDEXING_KEY_PATH", "data/credentials/google-indexing.json"
)
# Default per-site daily submission cap (Indexing API quota is 200/day/project;
# we stay under it). Per-site overrides live in the GoogleIndexingConfig table.
GOOGLE_INDEXING_DAILY_CAP = int(os.environ.get("GOOGLE_INDEXING_DAILY_CAP", "190"))

_config_logger = logging.getLogger(__name__)
# The embedding model is looked up on every index and query; say which one
# once, and again only when the selection changes.
_last_logged_embedding_model = None
_config_logger.info(f"Config initialized - GUAARDVARK_ROOT: {GUAARDVARK_ROOT}")
_config_logger.info(f"Config initialized - STORAGE_DIR: {STORAGE_DIR}")

ENHANCED_CONTEXT_ENABLED = os.environ.get("GUAARDVARK_ENHANCED_CONTEXT", "true").lower() == "true"
ADVANCED_RAG_ENABLED = os.environ.get("GUAARDVARK_ADVANCED_RAG", "true").lower() == "true"
CONTEXT_PERSISTENCE_DIR = _resolve_path("GUAARDVARK_CONTEXT_DIR", "data/context")

AGENT_BRAIN_ENABLED = os.environ.get("GUAARDVARK_AGENT_BRAIN", "true").lower() == "true"

BROWSER_AUTOMATION_ENABLED = os.environ.get("GUAARDVARK_BROWSER_AUTOMATION", "true").lower() == "true"
BROWSER_HEADLESS = os.environ.get("GUAARDVARK_BROWSER_HEADLESS", "true").lower() == "true"
BROWSER_MAX_PAGES = int(os.environ.get("GUAARDVARK_BROWSER_MAX_PAGES", "5"))
BROWSER_TIMEOUT = int(os.environ.get("GUAARDVARK_BROWSER_TIMEOUT", "30000"))

DESKTOP_AUTOMATION_ENABLED = os.environ.get("GUAARDVARK_DESKTOP_AUTOMATION", "false").lower() == "true"
GUI_AUTOMATION_ENABLED = os.environ.get("GUAARDVARK_GUI_AUTOMATION", "false").lower() == "true"
AGENT_BROWSER = os.environ.get("GUAARDVARK_AGENT_BROWSER", "")  # firefox|chromium|chrome (auto-detected if empty)

# Film Crew / Production Pipeline improvements
FILM_CREW_LIPSYNC_ENABLED = os.environ.get("GUAARDVARK_FILM_CREW_LIPSYNC", "false").lower() == "true"
FILM_CREW_PARALLEL_RENDER = os.environ.get("GUAARDVARK_FILM_CREW_PARALLEL", "false").lower() == "true"

ALLOWED_AUTOMATION_PATHS = [
    str(GUAARDVARK_ROOT / "data"),
    os.path.expanduser("~/Documents"),
    os.path.expanduser("~/Downloads"),
    "/tmp",
]
if os.environ.get("GUAARDVARK_ALLOWED_PATHS"):
    ALLOWED_AUTOMATION_PATHS.extend(os.environ.get("GUAARDVARK_ALLOWED_PATHS").split(":"))

ALLOWED_APPS = [
    "code", "code-insiders",
    "firefox", "firefox-esr", "chrome", "chromium", "chromium-browser",
    "gnome-terminal", "konsole", "xterm", "alacritty", "kitty", "ptyxis",
    "nautilus", "dolphin", "thunar", "nemo",
    "gedit", "kate", "nano", "vim",
    "libreoffice", "gimp", "inkscape", "vlc",
]
if os.environ.get("GUAARDVARK_ALLOWED_APPS"):
    ALLOWED_APPS.extend(os.environ.get("GUAARDVARK_ALLOWED_APPS").split(":"))

# MCP (Model Context Protocol) client. Server definitions live in
# data/config/mcp_servers.json (see mcp_servers.json.example) and/or the
# GUAARDVARK_MCP_SERVERS env var (same JSON shape).
MCP_ENABLED = os.environ.get("GUAARDVARK_MCP_ENABLED", "true").lower() == "true"
MCP_TIMEOUT = int(os.environ.get("GUAARDVARK_MCP_TIMEOUT", "30"))
MCP_CONNECT_TIMEOUT = int(os.environ.get("GUAARDVARK_MCP_CONNECT_TIMEOUT", "30"))
MCP_SERVERS_CONFIG = os.environ.get("GUAARDVARK_MCP_SERVERS", "")
MCP_CONFIG_FILE = os.environ.get(
    "GUAARDVARK_MCP_CONFIG_FILE",
    str(GUAARDVARK_ROOT / "data" / "config" / "mcp_servers.json"),
)
MCP_MAX_OUTPUT_CHARS = int(os.environ.get("GUAARDVARK_MCP_MAX_OUTPUT_CHARS", "16000"))
MCP_AUTOCONNECT = os.environ.get("GUAARDVARK_MCP_AUTOCONNECT", "true").lower() == "true"

# Uncle Claude configuration
CLAUDE_API_ENABLED = os.environ.get("GUAARDVARK_CLAUDE_API_ENABLED", "true").lower() == "true"
CLAUDE_DEFAULT_MODEL = os.environ.get("GUAARDVARK_CLAUDE_MODEL", "claude-sonnet-5-5")
CLAUDE_MAX_OUTPUT_TOKENS = int(os.environ.get("GUAARDVARK_CLAUDE_MAX_TOKENS", "4096"))
CLAUDE_MONTHLY_TOKEN_BUDGET = int(os.environ.get("GUAARDVARK_CLAUDE_TOKEN_BUDGET", "1000000"))
CLAUDE_ESCALATION_MODE = os.environ.get("GUAARDVARK_CLAUDE_ESCALATION_MODE", "manual")  # manual, smart, always

# Self-improvement configuration
SELF_IMPROVEMENT_ENABLED = os.environ.get("GUAARDVARK_SELF_IMPROVEMENT", "false").lower() == "true"
SELF_IMPROVEMENT_INTERVAL_HOURS = int(os.environ.get("GUAARDVARK_SELF_IMPROVEMENT_INTERVAL", "6"))
SELF_HEALING_ERROR_THRESHOLD = int(os.environ.get("GUAARDVARK_SELF_HEALING_THRESHOLD", "3"))
SELF_HEALING_WINDOW_MINUTES = int(os.environ.get("GUAARDVARK_SELF_HEALING_WINDOW", "60"))

# KV Cache optimization
COMPACTION_THRESHOLD = float(os.environ.get("GUAARDVARK_COMPACTION_THRESHOLD", "0.7"))
# Dedup threshold for embedding models with no measured entry below: 0.92, the lowest
# value measured for any model (see CHUNK_SIMILARITY_THRESHOLDS_BY_MODEL). The previous
# 0.85 counted 3-16% of clearly distinct passage pairs as copies on all three measured
# models. Not measured for other models; add an entry when one is.
CHUNK_SIMILARITY_THRESHOLD = float(os.environ.get("GUAARDVARK_CHUNK_SIMILARITY_THRESHOLD", "0.92"))

# Per-model dedup cosine thresholds. Cosine-similarity distributions differ by embedding
# model, so a single global threshold mis-dedups (drops everything or nothing) when the
# active model changes. Match on a substring of the active model name; unknown models fall
# back to CHUNK_SIMILARITY_THRESHOLD (0.92). Calibrate new entries by measurement — do NOT guess.
#
# Measured 2026-09-30 on the cosine deduplicate_chunks computes (text[:500], model document
# prefix) over the fused pools of graded queries (56 on nomic, 33 on embeddinggemma, 23 on
# qwen3; product docs, public equipment manuals, 30 Linux man pages; 3.2k-7.1k passage
# pairs per model; a 16 GB NVIDIA card). Each value is the lowest at which <= 0.2% of
# distinct pairs (< 50% shared word 3-grams) count as copies; 0.85 counted 3-16% of them
# and cut nomic's candidate pool from 16.3 to 8.7.
# Against 0.85, with the cross-encoder order kept, nDCG@5 rose 0.643 -> 0.792 (nomic),
# 0.705 -> 0.759 (embeddinggemma), 0.835 -> 0.852 (qwen3-embedding:4b).
CHUNK_SIMILARITY_THRESHOLDS_BY_MODEL = {
    "nomic-embed-text": 0.96,
    "embeddinggemma": 0.92,
    "qwen3-embedding:4b": 0.92,
}


def get_dedup_threshold(model_name: str) -> float:
    """Resolve the near-duplicate cosine threshold for the active embedding model.

    GUAARDVARK_CHUNK_SIMILARITY_THRESHOLD, when set, wins over every per-model entry.
    Otherwise a measured entry applies, and any other model gets
    CHUNK_SIMILARITY_THRESHOLD.
    """
    explicit = os.environ.get("GUAARDVARK_CHUNK_SIMILARITY_THRESHOLD", "").strip()
    if explicit:
        try:
            return float(explicit)
        except ValueError:
            pass
    name = (model_name or "").lower()
    for key, val in CHUNK_SIMILARITY_THRESHOLDS_BY_MODEL.items():
        if key in name:
            return val
    return CHUNK_SIMILARITY_THRESHOLD


# Without a cross-encoder score (the reranker is installed separately), a retrieved
# passage counts as unrelated to the message when the vector leg's cosine for it is
# below this floor and it shares no word that few passages in the index contain.
# Per model, matched on a substring of the active model name, longest key first; a
# model not listed gets no floor.
#
# Measured 2026-11-08 on a single 400-byte note and on 8,664 passages (mission
# reports, product docs, short notes): 34 questions the documents answer, 30 messages
# they do not (a haiku, the capital of France, a recipe, ...), and the 78 answering
# passages of the chat passage-check set. nomic-embed-text, which every install pulls:
# the unrelated messages scored 0.39-0.56 against the note, except "three fruits that
# grow in an orchard" (0.73); answering passages without a shared rare word scored
# 0.68 or more, except two broad questions ("Tell me about Apollo 13." 0.59, "so what
# does this app actually do?" 0.52). At 0.60, 29 of the 30 lost the note; on the large
# index 105 of 170 unrelated top-5 passages stay, where only the cross-encoder
# separates well. embeddinggemma and embeddinggemma-2 were measured the same way.
VECTOR_RELEVANCE_FLOORS = {
    "nomic-embed-text": 0.60,
    "embeddinggemma-2": 0.62,
    "embeddinggemma": 0.30,
}


def get_vector_relevance_floor(model_name: str):
    """The vector-leg cosine a passage needs to count as related, or None.

    GUAARDVARK_RAG_MIN_VECTOR_SCORE overrides the measured value; 0 turns the
    floor off.
    """
    raw = os.environ.get("GUAARDVARK_RAG_MIN_VECTOR_SCORE", "").strip()
    if raw:
        try:
            return float(raw) or None
        except ValueError:
            pass
    name = (model_name or "").lower()
    for key in sorted(VECTOR_RELEVANCE_FLOORS, key=len, reverse=True):
        if key in name:
            return VECTOR_RELEVANCE_FLOORS[key]
    return None


# The retrieval prompts each embedding model was trained with: "query" goes before a
# search query, "document" before every passage at index time. Matched on a substring
# of the model name, longest key first; a model not listed gets no prompt.
#
# Strings as published, from each model's config_sentence_transformers.json
# ("prompts") or, where that has none, its model card. They are stored without the
# trailing space: OllamaEmbedding joins prompt and text with one space, which gives
# the published form for every entry except Qwen3, whose card writes "Query:" with
# no space before the query.
#
# "index": whether a new index embeds with these prompts. On only where a run
# through search_with_llamaindex measured a gain; off leaves both sides unprompted,
# as before. Each index records the prompts its vectors were embedded with
# (backend/services/embedding_prompts.py), so an index keeps what it was built with
# until it is re-indexed.
#
# Measured 2026-11-09: 8,663 passages (mission reports, product docs, notes), 45
# hand-written questions with a known answering passage, keyword leg on, no
# cross-encoder; MRR@10 of the returned list (and of the vector leg alone),
# unprompted -> prompted. "Unrelated kept": of the top-5 passages for 30 messages
# the documents do not answer, how many stay above VECTOR_RELEVANCE_FLOORS.
#   embeddinggemma-2    0.309 -> 0.397  (vector 0.392 -> 0.510)  unrelated kept 106 -> 71
#   embeddinggemma      0.412 -> 0.493  (vector 0.542 -> 0.662)  unrelated kept  48 -> 42
#   nomic-embed-text    0.381 -> 0.374  (vector 0.521 -> 0.506)  unrelated kept  47 -> 64
#   qwen3-embedding:4b  0.438 -> 0.433  (vector 0.555 -> 0.492)  query prompt only, no floor
# No answering passage fell below a floor either way. The other entries were not measured.
EMBEDDING_PROMPTS = {
    # ai.google.dev/gemma/docs/embeddinggemma/model_card (retrieval query / document)
    "embeddinggemma": {"query": "task: search result | query:", "document": "title: none | text:",
                       "index": True},
    # huggingface.co/google/embeddinggemma-2 config_sentence_transformers.json
    "embeddinggemma-2": {"query": "task: search result | query:", "document": "title: none | text:",
                         "index": True},
    # huggingface.co/nomic-ai/nomic-embed-text-v1.5 README
    "nomic-embed-text": {"query": "search_query:", "document": "search_document:", "index": False},
    # huggingface.co/Qwen/Qwen3-Embedding-4B config_sentence_transformers.json
    "qwen3-embedding": {
        "query": "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:",
        "document": None,
        "index": False,
    },
    # huggingface.co/mixedbread-ai/mxbai-embed-large-v1 config_sentence_transformers.json
    "mxbai-embed-large": {"query": "Represent this sentence for searching relevant passages:", "document": None,
                          "index": False},
    # huggingface.co/BAAI/bge-m3 README: no instruction on queries or passages
    "bge-m3": {"query": None, "document": None, "index": False},
    # huggingface.co/BAAI/bge-large-en-v1.5 README (bge-*-en-v1.5)
    "bge": {"query": "Represent this sentence for searching relevant passages:", "document": None,
            "index": False},
    # huggingface.co/Snowflake/snowflake-arctic-embed-l-v2.0 config_sentence_transformers.json
    "arctic-embed2": {"query": "query:", "document": None, "index": False},
    # huggingface.co/Snowflake/snowflake-arctic-embed-l config_sentence_transformers.json
    "arctic-embed": {"query": "Represent this sentence for searching relevant passages:", "document": None,
                     "index": False},
    # huggingface.co/intfloat/e5-large-v2 README
    "e5": {"query": "query:", "document": "passage:", "index": False},
}


def get_embedding_prompts(model_name: str, for_index: bool = False) -> tuple:
    """(query_prompt, document_prompt) declared for an embedding model; None for none.

    ``for_index`` gives the pair a new index embeds with: the declared one where the
    entry's "index" is on, else none.
    """
    name = (model_name or "").lower()
    for key in sorted(EMBEDDING_PROMPTS, key=len, reverse=True):
        if key in name:
            entry = EMBEDDING_PROMPTS[key]
            if for_index and not entry.get("index"):
                return None, None
            return entry.get("query") or None, entry.get("document") or None
    return None, None

# RAG Autoresearch configuration
AUTORESEARCH_ENABLED = os.environ.get("GUAARDVARK_AUTORESEARCH_ENABLED", "true").lower() == "true"
AUTORESEARCH_IDLE_MINUTES = int(os.environ.get("GUAARDVARK_AUTORESEARCH_IDLE_MINUTES", "10"))
AUTORESEARCH_MAX_EXPERIMENT_DURATION = 300  # floor for the per-experiment deadline (seconds)
# The real deadline is max(floor, HEADROOM x pairs x measured seconds per pair).
# Measured 2026-08-30 on gemma4 12B via Ollama: the 18-pair baseline took ~600s,
# so a fixed 300s crashed every experiment at exactly 300.7s. F1 judges a subset
# and F2 may re-run the full set, hence 2x the full-set estimate.
AUTORESEARCH_EXPERIMENT_DEADLINE_HEADROOM = 2.0
# Before any pair cost has been measured (fresh box, or a baseline cached by an
# older build) the floor is a trap: on 2026-08-30 the F0 retrieval screen alone
# took ~400s because Ollama swapped the 12B answer model and the 4B embedding
# model on every pair, and three experiments in a row died at "calls=0". The
# first experiment gets this instead; every later one uses measurements.
AUTORESEARCH_EXPERIMENT_DEADLINE_UNMEASURED = 1800
AUTORESEARCH_MAX_LLM_CALLS_PER_EXPERIMENT = 200
AUTORESEARCH_PHASE_PLATEAU_THRESHOLD = 10  # consecutive discards before phase advance
# Keep bar matches run-end confirmation (research_run_service). Any smaller
# positive delta is LLM-judge jitter, not a real improvement — measured
# against the 2026-08 overnight ledgers where 0.001 keeps promoted noise.
AUTORESEARCH_KEEP_MIN_DELTA = 0.05
# TPE-lite needs a handful of scored trials before it beats LLM/random.
AUTORESEARCH_TPE_MIN_HISTORY = 8
# Drop parse-failed judge pairs from the mean; crash the experiment if more
# than this fraction of the judged set failed to parse.
AUTORESEARCH_PARSE_FAIL_CRASH_RATIO = 0.5
# Bounds that keep the loop finite and paced. A single loop invocation may never
# run unbounded (the 2026-08-07..10 runaway spun ~3,500 no-op experiments/second
# for 3.4 days = 134M rows, because 0 eval pairs made each "experiment" a 1ms
# discard and max_experiments=0 meant forever). Real evals take minutes, so the
# floor costs nothing; a degenerate fast-fail can no longer spin.
AUTORESEARCH_MAX_EXPERIMENTS_PER_RUN = 25   # cap when caller passes 0/unbounded
AUTORESEARCH_MIN_EXPERIMENT_INTERVAL = 5.0  # seconds between experiments, minimum
AUTORESEARCH_MIN_CORPUS_SIZE = 10  # minimum indexed documents to enable
AUTORESEARCH_SHADOW_CORPUS_SIZE = 100  # documents in shadow eval corpus
# Overnight default. 100 pairs × (answer + judge) on local Ollama ate a 6h
# window for ~10 noisy trials (2026-08). 30 pairs + a 20-pair F1 judge
# subset leaves room for >20 trials in 6h. Explicit regenerate may still
# request up to AUTORESEARCH_EVAL_PAIR_REGENERATE_MAX.
AUTORESEARCH_EVAL_PAIR_TARGET = 30
AUTORESEARCH_EVAL_PAIR_REGENERATE_MAX = 100
AUTORESEARCH_JUDGE_SUBSET = 20  # F1 LLM-judge sample; F2 is the full active set
AUTORESEARCH_STALENESS_SAMPLE_RATE = 0.1  # fraction of pairs to spot-check
AUTORESEARCH_STALENESS_THRESHOLD = 0.2  # fraction of stale pairs triggering regen

# Default RAG experiment parameters. These MUST mirror actual production
# behavior (the values retrieval uses when nothing is promoted), so that an
# experiment's baseline measures the system users actually experience:
# reranking defaults ON (the cross-encoder, GUAARDVARK_RERANK_CROSS_ENCODER,
# else MMR, GUAARDVARK_RERANK_ENABLED; False turns both off in
# search_with_llamaindex), alpha matches the GUAARDVARK_HYBRID_SEARCH_ALPHA
# default, chat returns 3 chunks.
# dedup_threshold is not listed: production resolves it per embedding model
# (get_dedup_threshold), and rag_autoresearch_service adds that value to the
# baseline each time it loads the experiment config.
AUTORESEARCH_DEFAULT_PARAMS = {
    # Phase 1 — query-time
    "top_k": 5,
    "context_window_chunks": 3,
    "reranking_enabled": True,
    "query_expansion": False,
    "hybrid_search_alpha": 0.3,
    # Phase 2 — index-time
    "chunk_size": 1000,
    "chunk_overlap": 200,
    "use_semantic_splitting": False,
    "use_hierarchical_splitting": False,
    "extract_entities": False,
    "preserve_structure": False,
}

PROTECTED_RAG_PARAMS = []  # params autoresearch cannot touch (user-configurable)

# Protected files (cannot be modified by self-improvement)
PROTECTED_FILES = [
    "backend/services/claude_advisor_service.py",
    "backend/services/self_improvement_service.py",
    "backend/services/tool_execution_guard.py",
    "backend/services/guarded_code_service.py",
    "backend/tools/agent_tools/code_manipulation_tools.py",
    "backend/app.py",
    "backend/config.py",
    "backend/models.py",
    "killswitch.sh",
    "stop.sh",
    "start.sh",
]

UPLOAD_FOLDER = UPLOAD_DIR
CLIENT_LOGO_FOLDER = str(Path(UPLOAD_DIR) / "logos")
SYSTEM_DIR = str(Path(STORAGE_DIR) / "system")

if GUAARDVARK_MODE == "test":
    tmp_root = Path(tempfile.gettempdir()) / "guaardvark_test"
    UPLOAD_DIR = str(tmp_root / "uploads")
    UPLOAD_FOLDER = UPLOAD_DIR
    CLIENT_LOGO_FOLDER = str(Path(UPLOAD_DIR) / "logos")
    SYSTEM_DIR = str(Path(STORAGE_DIR) / "system")
    STORAGE_DIR = str(tmp_root / "storage")
    OUTPUT_DIR = str(tmp_root / "outputs")
    CACHE_DIR = str(tmp_root / "cache")
    LOG_DIR = str(tmp_root / "logs")
    BACKUP_DIR = str(tmp_root / "backups")

# The package __init__ chose the NLTK data folder before .env was read; use the
# cache root resolved here in case .env put it somewhere else.
from backend.nltk_data import install as _install_nltk_data
_install_nltk_data(CACHE_DIR)

INDEX_ROOT = STORAGE_DIR

DEFAULT_INDEX_PROJECT_ID = None

# PostgreSQL is the default database.
# DATABASE_URL is set automatically by start_postgres.sh in .env,
# or can be overridden manually for advanced setups.
_DEFAULT_DATABASE_URL = "postgresql://guaardvark:guaardvark@localhost:5432/guaardvark"

def mask_dsn(url: str) -> str:
    """The URL with its password replaced, for logs. A truncated DSN still
    leaked the first characters of the password."""
    import re as _re
    return _re.sub(r"://([^:/@]+):[^@]*@", r"://\1:***@", url or "")


_env_db_url = os.environ.get("DATABASE_URL")
if _env_db_url:
    allowed_schemes = ["postgresql", "postgres"]
    if any(_env_db_url.startswith(f"{scheme}://") for scheme in allowed_schemes):
        DATABASE_URL = _env_db_url
        _config_logger.info(f"Using DATABASE_URL from environment: {mask_dsn(_env_db_url)}")
    else:
        _config_logger.warning(
            f"DATABASE_URL has unsupported scheme: {_env_db_url[:20]}... "
            f"Falling back to default PostgreSQL."
        )
        DATABASE_URL = _DEFAULT_DATABASE_URL
else:
    DATABASE_URL = _DEFAULT_DATABASE_URL
    _config_logger.info(f"Using default DATABASE_URL: {DATABASE_URL[:50]}...")

DEFAULT_LLM = None
DEFAULT_EMBEDDING_MODEL = None
# Use 127.0.0.1, not "localhost": on macOS "localhost" resolves to both ::1 and
# 127.0.0.1, and if Ollama is bound IPv4-only (the default for Ollama.app and
# `brew services`), a connect to the ::1 address can fail — so the backend "can't see"
# an Ollama that other apps reach fine. 127.0.0.1 is unambiguous. Override with the
# OLLAMA_BASE_URL env var (full URL) to point Guaardvark at an Ollama elsewhere.
OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
ACTIVE_MODEL_FILE = os.path.join(STORAGE_DIR, "active_model.json")

# GPU Memory Orchestrator settings
GPU_QUALITY_TIER = os.environ.get("GUAARDVARK_GPU_QUALITY_TIER", "balanced")
GPU_EVICTION_GRACE_SECONDS = int(os.environ.get("GUAARDVARK_GPU_EVICTION_GRACE", "30"))
GPU_IDLE_TIMEOUT_SECONDS = int(os.environ.get("GUAARDVARK_GPU_IDLE_TIMEOUT", "300"))


def _read_saved_model_name():
    """Read the user's saved model choice from active_model.json (no DB, no Flask context needed)."""
    import json
    try:
        if os.path.isfile(ACTIVE_MODEL_FILE):
            with open(ACTIVE_MODEL_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                name = data.get("active_model", "").strip() if isinstance(data, dict) else ""
                if name:
                    return name
    except Exception:
        pass
    return None


_probed_tier: dict = {}


def _probed_tier_chat_model() -> "str | None":
    """The tier's chat model from a live GPU and RAM probe, once per process.

    A container has no cached hardware profile, and under WSL2 (Docker Desktop
    on Windows) the NVIDIA driver leaves no /proc/driver/nvidia, so the marker
    check below sees no GPU. The detector's own probe asks nvidia-smi, which
    works there. Returns None when the probe finds nothing to go on.
    """
    if "chat" not in _probed_tier:
        chat = None
        try:
            import platform
            from backend.services import hardware_policy as hp
            from backend.services.hardware_detector import HardwareDetector

            det = HardwareDetector()
            gpu = det._probe_gpu() or {}
            ram = (det._probe_ram() or {}).get("total_gb", 0)
            if gpu or ram:
                chat = hp.model_tier(ram, gpu, platform.machine())["chat"]
        except Exception:
            chat = None
        _probed_tier["chat"] = chat
    return _probed_tier["chat"]


def _hardware_default_llm() -> str:
    """Hardware-aware hard fallback for the default chat model.

    hardware_policy.model_tier decides, from the cached hardware profile when
    there is one. Without it: a small box (≤8GB RAM) or an ARM board without an
    NVIDIA GPU gets the small model, anything else the standard one only when an
    NVIDIA driver is present (the GPU's memory is not known here).
    GUAARDVARK_DEFAULT_LLM always overrides. Detection failure stays defensive
    and never crashes.
    """
    env = os.environ.get("GUAARDVARK_DEFAULT_LLM")
    if env:
        return env
    try:
        from backend.services import hardware_policy as hp
        from backend.services.hardware_detector import HardwareDetector

        path = os.environ.get("GUAARDVARK_HARDWARE_JSON",
                              os.path.expanduser("~/.guaardvark/hardware.json"))
        profile = HardwareDetector().read_profile(path)
        if profile:
            ram = (profile.get("ram", {}) or {}).get("total_gb", 0)
            return hp.model_tier(ram, profile.get("gpu", {}) or {}, profile.get("arch", ""))["chat"]
    except Exception:
        pass
    live = _probed_tier_chat_model()
    if live:
        return live
    try:
        import platform
        arch = platform.machine().lower()
        ram_gb = 0
        try:
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        ram_gb = int(line.split()[1]) / 1024 / 1024
                        break
        except OSError:
            ram_gb = 0
        nvidia = os.path.exists("/proc/driver/nvidia/version")
        if (arch in ("aarch64", "arm64") and not nvidia) or (0 < ram_gb <= 8):
            return "qwen3.5:2b" if 0 < ram_gb <= 5 else "qwen3.5:4b"
        if not nvidia:
            return "qwen3.5:4b"
    except Exception:
        pass
    return "gemma4:12b"


_saved_model_warned: set = set()


def _warn_saved_model_cannot_chat(saved: str, used: str) -> None:
    """Say once per saved model that it was passed over, and for what."""
    if saved in _saved_model_warned:
        return
    _saved_model_warned.add(saved)
    _config_logger.warning(
        "The saved chat model %s cannot chat (Ollama lists it as an embedding or decision "
        "model); using %s instead. Pick a chat model in Settings to stop this.",
        saved, used,
    )


def get_default_llm():
    """Return the active LLM model name.

    Priority: saved user choice (if model still available and can chat) > preference list > first text model.
    A saved model Ollama says cannot chat (known_not_to_chat: an embedding or
    decision model) is passed over with a warning.
    """
    try:
        import requests
        from backend.utils.ollama_resource_manager import is_text_chat_model, known_not_to_chat

        response = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=5)
        if response.status_code != 200:
            saved = _read_saved_model_name()
            return saved or _hardware_default_llm()

        models = response.json().get('models', [])
        available_names = {m.get('name', '') for m in models}

        # 1. Prefer the user's saved model if it's still available in Ollama and can chat
        saved = _read_saved_model_name()
        passed_over = None
        if saved and saved in available_names:
            if not known_not_to_chat(saved):
                return saved
            passed_over = saved

        # 2. Fall back to preference list
        preferred_patterns = [
            'llama3.1',
            'llama3',
            'gemma',
            'phi',
            'mistral',
        ]

        def _first_chat_model():
            for pattern in preferred_patterns:
                for model in models:
                    name = model.get('name', '').lower()
                    if not is_text_chat_model(name):
                        continue
                    if pattern in name and ':' in name:
                        return model.get('name')

            # 3. Any text chat model
            for model in models:
                name = model.get('name', '').lower()
                if is_text_chat_model(name):
                    return model.get('name')
            return None

        pick = _first_chat_model()
        if passed_over:
            # Never hand back a model known not to chat, even with nothing better installed.
            pick = pick or _hardware_default_llm()
            _warn_saved_model_cannot_chat(passed_over, pick)
        if pick:
            return pick

    except Exception:
        pass

    saved = _read_saved_model_name()
    return saved or _hardware_default_llm()


# ``cpu_query_ms`` is one search question embedded on the CPU with the model
# already loaded there (Ollama, num_gpu 0), measured 2026-12-30 on a six-core
# i5-9600K: embeddinggemma-2 35 ms (1.6 s to load, against 6 ms on the card;
# eight 500-character passages 0.15 s). A model without it is never moved to
# the CPU for a search (qwen3-embedding:4b took 1.2 s a call there); a row gets
# it only together with a measured ``vram_mb``, since the move is decided on
# both. embeddinggemma-2's 1,650 MB is what the card's use rose by when it
# loaded. nomic-embed-text took 19 ms on the same CPU; its card use is not
# measured yet.
def get_embedding_vram_estimates() -> dict:
    return {
        "qwen3-embedding:4b-q4_K_M": {"vram_mb": 2400, "dimensions": 2560},
        "qwen3-embedding": {"vram_mb": 2400, "dimensions": 2560},
        "embeddinggemma-2": {"vram_mb": 1650, "dimensions": 768, "cpu_query_ms": 35},
        "embeddinggemma:latest": {"vram_mb": 800, "dimensions": 768},
        "embeddinggemma": {"vram_mb": 800, "dimensions": 768},
        "nomic-embed-text": {"vram_mb": 400, "dimensions": 768},
        "all-minilm": {"vram_mb": 150, "dimensions": 384},
    }


def embedding_estimate(model_name: str) -> dict:
    """The get_embedding_vram_estimates row for ``model_name``: the row keyed by
    its full name, else by its name without the tag; {} for a model not listed.
    Never by a part of the name: another model that shares a prefix has its own
    size and speed."""
    name = (model_name or "").strip().lower()
    estimates = get_embedding_vram_estimates()
    return estimates.get(name) or estimates.get(name.split(":")[0]) or {}


def get_embedding_keep_alive():
    """Hardware-aware keep_alive for embedding-model Ollama clients.

    - GPU present: a short TTL (env GUAARDVARK_EMBED_KEEP_ALIVE_GPU, default "5m") so the
      model frees VRAM after idle but isn't reloaded on every query within a session.
    - No GPU: keep resident (env GUAARDVARK_EMBED_KEEP_ALIVE_CPU, default "-1") so a
      CPU-resident model isn't reloaded from disk every idle cycle. RAM-pressure eviction is
      handled separately by the orchestrator — so "resident" does NOT mean "pinned forever".
    Returns an int when the value is numeric (Ollama: seconds, -1 = forever), else the string.
    """
    try:
        from backend.services.gpu_resource_coordinator import has_gpu
        gpu = has_gpu()
    except Exception:
        gpu = False
    val = (os.environ.get("GUAARDVARK_EMBED_KEEP_ALIVE_GPU", "5m") if gpu
           else os.environ.get("GUAARDVARK_EMBED_KEEP_ALIVE_CPU", "-1"))
    try:
        return int(val)
    except (TypeError, ValueError):
        return val


def get_chat_keep_alive():
    """Hardware-aware keep_alive for the chat LLM Ollama clients.

    The chat model (~10-12GB) used to be pinned "24h" at every instantiation, which made
    it squat the GPU on this shared 16GB box — the documented root cause of image/video
    CUDA OOM (decision 2026-06-01: move to a short TTL). This mirrors get_embedding_keep_alive:
    - GPU present: a short TTL (env GUAARDVARK_CHAT_KEEP_ALIVE_GPU, default "15m") so the
      model frees VRAM after idle and the GPU orchestrator's eviction actually sticks instead
      of being re-pinned on the next chat call. A ~1-2s reload after >15m idle is acceptable UX.
    - No GPU: keep resident (env GUAARDVARK_CHAT_KEEP_ALIVE_CPU, default "-1") so a CPU box
      isn't reloading the model from disk every idle cycle. RAM-pressure eviction is handled
      separately by the orchestrator — "resident" does NOT mean "pinned forever".
    Keep ready (Settings → Models, backend/services/chat_keep_ready.py) asks for -1 on any box;
    the orchestrator still evicts the model for exclusive GPU work.
    Returns an int when numeric (Ollama: seconds, -1 = forever), else the string (e.g. "15m").
    """
    from backend.services.chat_keep_ready import keep_ready_on
    if keep_ready_on():
        return -1
    try:
        from backend.services.gpu_resource_coordinator import has_gpu
        gpu = has_gpu()
    except Exception:
        gpu = False
    val = (os.environ.get("GUAARDVARK_CHAT_KEEP_ALIVE_GPU", "15m") if gpu
           else os.environ.get("GUAARDVARK_CHAT_KEEP_ALIVE_CPU", "-1"))
    try:
        return int(val)
    except (TypeError, ValueError):
        return val


def default_advanced_rag() -> bool:
    """Hardware-aware default for advanced_rag when neither DB setting nor env var is set.
    ON (vector RAG) with a GPU; OFF on CPU-only so a fresh Pi/laptop install isn't running
    heavy vector retrieval out of the box. Env GUAARDVARK_ADVANCED_RAG always overrides."""
    env = os.environ.get("GUAARDVARK_ADVANCED_RAG")
    if env is not None:
        return env.lower() == "true"
    try:
        from backend.services.gpu_resource_coordinator import has_gpu
        return has_gpu()
    except Exception:
        return True


def _get_gpu_vram_info() -> dict:
    import subprocess
    result = {"total_vram_mb": 0, "used_by_models_mb": 0, "budget_mb": 0}

    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5
        )
        if proc.returncode == 0 and proc.stdout.strip():
            result["total_vram_mb"] = int(proc.stdout.strip().split("\n")[0])
    except Exception:
        pass

    try:
        import requests
        ps_response = requests.get(f"{OLLAMA_BASE_URL}/api/ps", timeout=5)
        if ps_response.status_code == 200:
            for model in ps_response.json().get("models", []):
                name = model.get("name", "").lower()
                if "embed" not in name and "minilm" not in name:
                    vram_bytes = model.get("size_vram", 0)
                    result["used_by_models_mb"] += vram_bytes // (1024 * 1024)
    except Exception:
        pass

    safety_margin_mb = 500
    result["budget_mb"] = max(0, result["total_vram_mb"] - result["used_by_models_mb"] - safety_margin_mb)
    return result


_SAVED_EMBED_TTL_S = 10.0
_saved_embed_cache: dict = {"at": 0.0, "value": None}
_saved_embed_engine = None


def _saved_embedding_model_outside_app() -> str | None:
    """The Settings choice, read straight from the settings table.

    Import-time configuration, Celery workers and scripts have no Flask app
    context, so the ORM lookup fails there and the env var or auto-selection
    used to win. The workers then embedded with a different model than the one
    chosen in Settings, writing into another width's table while chat searched
    the chosen one. Cached briefly because retrieval asks on every query.
    """
    import time as _time
    global _saved_embed_engine
    now = _time.monotonic()
    if now - _saved_embed_cache["at"] < _SAVED_EMBED_TTL_S:
        return _saved_embed_cache["value"]
    value = None
    try:
        from sqlalchemy import create_engine, text
        from sqlalchemy.pool import NullPool
        if _saved_embed_engine is None:
            _saved_embed_engine = create_engine(
                DATABASE_URL, poolclass=NullPool, connect_args={"connect_timeout": 3},
            )
        with _saved_embed_engine.connect() as conn:
            row = conn.execute(
                text("SELECT value FROM settings WHERE key = :k"),
                {"k": "active_embedding_model"},
            ).first()
        value = (row[0] or None) if row else None
    except Exception as e:
        _config_logger.debug(f"Saved embedding model not readable outside the app: {e}")
    _saved_embed_cache.update(at=now, value=value)
    return value


def get_saved_embedding_model() -> str | None:
    """The embedding model chosen in Settings, or None when none was saved."""
    try:
        from flask import has_app_context
        in_app = has_app_context()
    except Exception:
        in_app = False
    if not in_app:
        return _saved_embedding_model_outside_app()
    try:
        from backend.models import Setting, db
        setting = db.session.get(Setting, "active_embedding_model")
        return (setting.value or None) if setting else None
    except Exception as e:
        _config_logger.debug(f"DB not available for embedding model lookup: {e}")
        return None


def get_active_embedding_model() -> str:
    # The model chosen in Settings wins, in every process. Then the env var
    # (first boot, before anything is saved), then auto-selection.
    try:
        from flask import has_app_context
        in_app = has_app_context()
    except Exception:
        in_app = False
    if in_app:
        try:
            from backend.models import Setting, db
            if db and Setting:
                setting = db.session.get(Setting, "active_embedding_model")
                if setting and setting.value:
                    global _last_logged_embedding_model
                    if setting.value != _last_logged_embedding_model:
                        _last_logged_embedding_model = setting.value
                        _config_logger.info(f"Using user-selected embedding model: {setting.value}")
                    return setting.value
        except Exception as e:
            _config_logger.debug(f"DB not available for embedding model lookup: {e}")
    else:
        saved = _saved_embedding_model_outside_app()
        if saved:
            _config_logger.debug(f"Using saved embedding model (no app context): {saved}")
            return saved

    # Env var override (useful when DB is not ready at startup)
    env_model = os.environ.get("GUAARDVARK_EMBEDDING_MODEL")
    if env_model:
        _config_logger.info(f"Using embedding model from env var: {env_model}")
        return env_model

    try:
        import requests
        response = requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=5)
        available_models = [m["name"] for m in response.json().get("models", [])]
    except Exception:
        return "nomic-embed-text"

    vram_estimates = get_embedding_vram_estimates()

    try:
        vram_info = _get_gpu_vram_info()
        total_vram = vram_info["total_vram_mb"]
        budget = vram_info["budget_mb"]
        has_gpu = total_vram > 0
    except Exception:
        total_vram = 0
        budget = 0
        has_gpu = False

    # Candidate models ordered by quality. Includes 1024-dim group
    # (mxbai, snowflake, bge) which are interchangeable without reindexing.
    candidate_models = [
        "mxbai-embed-large",
        "qwen3-embedding:4b-q4_K_M",
        "snowflake-arctic-embed:l",
        "bge-m3",
        "snowflake-arctic-embed2",
        "embeddinggemma:latest",
        "embeddinggemma",
        "nomic-embed-text",
        "all-minilm",
    ]

    def _model_matches(candidate, available):
        c = candidate.lower()
        a = available.lower()
        a_base = a.split(":")[0]
        return c == a or c == a_base or c.split(":")[0] == a_base

    if has_gpu:
        _config_logger.info(
            f"VRAM-aware embedding selection: total={total_vram}MB, "
            f"used_by_chat={vram_info['used_by_models_mb']}MB, budget={budget}MB"
        )
        for candidate in candidate_models:
            est = vram_estimates.get(candidate, {}).get("vram_mb", 99999)
            if est > budget:
                continue
            for available in available_models:
                if _model_matches(candidate, available):
                    _config_logger.info(
                        f"Selected embedding model: {available} "
                        f"(est. {est}MB, budget {budget}MB)"
                    )
                    return available
    else:
        _config_logger.info("No GPU detected — selecting CPU-friendly embedding model")
        for candidate in reversed(candidate_models):
            for available in available_models:
                if _model_matches(candidate, available):
                    _config_logger.info(f"Selected CPU embedding model: {available}")
                    return available

    if available_models:
        return available_models[0]
    return "nomic-embed-text"


def get_default_embedding_model():
    try:
        from llama_index.embeddings.ollama import OllamaEmbedding

        model_name = get_active_embedding_model()
        logging.getLogger(__name__).info(f"Using Ollama embedding model: {model_name}")

        return OllamaEmbedding(
            model_name=model_name,
            base_url=OLLAMA_BASE_URL,
        )
    except Exception as e:
        raise RuntimeError(
            f"Failed to initialize embedding model: {e}. "
            f"Please ensure Ollama is running with an embedding model available."
        ) from e


if DEFAULT_LLM is None:
    try:
        DEFAULT_LLM = get_default_llm()
    except Exception as _llm_err:
        logging.warning("Could not initialize default LLM: %s", _llm_err)
        DEFAULT_LLM = None
if DEFAULT_EMBEDDING_MODEL is None:
    try:
        DEFAULT_EMBEDDING_MODEL = get_default_embedding_model()
    except Exception as _embed_err:
        logging.warning("Could not initialize default embedding model: %s", _embed_err)
        DEFAULT_EMBEDDING_MODEL = None

_llm_timeout_env = os.getenv("GUAARDVARK_LLM_REQUEST_TIMEOUT")
LLM_REQUEST_TIMEOUT = float(_llm_timeout_env) if _llm_timeout_env else 7200.0
if _llm_timeout_env:
    logging.info(
        "GUAARDVARK_LLM_REQUEST_TIMEOUT overridden via environment: %s", LLM_REQUEST_TIMEOUT
    )

INDEXING_USE_CUDA = os.getenv("GUAARDVARK_INDEXING_USE_CUDA", "auto").lower()

if INDEXING_USE_CUDA not in ["auto", "force_cpu", "force_cuda"]:
    logging.warning(f"Invalid INDEXING_USE_CUDA value: {INDEXING_USE_CUDA}. Using 'auto'.")
    INDEXING_USE_CUDA = "auto"

SECRET_KEY = os.environ.get("SECRET_KEY")
if not SECRET_KEY:
    if GUAARDVARK_MODE == "production":
        raise ValueError("SECRET_KEY environment variable must be set in production mode")
    else:
        # Not logged here: every `python -m backend...` one-shot imports this
        # module. The server reports a default key in its startup security
        # checks (backend/app.py).
        SECRET_KEY = "dev-secret-key-change-in-production"

METRICS_LOG_LEVEL = os.environ.get("GUAARDVARK_METRICS_LOG_LEVEL", "WARNING").upper()

AGENTIC_MAX_TOKENS_FINAL = int(os.environ.get("GUAARDVARK_AGENTIC_MAX_TOKENS", "4096"))
# Ollama counts a thinking model's reasoning tokens against num_predict, so with
# thinking on the visible answer would be cut short unless the budget grows by
# roughly the reasoning length. 4096 equals the answer budget: a 300-word request
# on gemma4-12b produced ~6.4k chars (~2k tokens) of reasoning, so this leaves
# headroom for longer chains without an open-ended ceiling.
AGENTIC_THINKING_TOKEN_BUDGET = int(os.environ.get("GUAARDVARK_AGENTIC_THINKING_TOKENS", "4096"))
AGENTIC_HISTORY_LIMIT = int(os.environ.get("GUAARDVARK_AGENTIC_HISTORY_LIMIT", "30"))

CHAT_HISTORY_LIMIT_FOR_ENGINE = (
    40
)
CHAT_HISTORY_MAX_TOKENS_FOR_ENGINE = (
    3072
)
CHAT_MEMORY_TOKEN_LIMIT = (
    4096
)

PROJECT_INDEX_MODE = os.environ.get("GUAARDVARK_PROJECT_INDEX_MODE", "global").lower()

# Honoured by backend/celery_app.py, which reads the variable itself.
DISABLE_CELERY = os.environ.get("DISABLE_CELERY", "").strip().lower() in ("1", "true", "yes")

# ---- Cluster Foundation (spec §6.2) ------------------------------------
CLUSTER_ENABLED = os.getenv("CLUSTER_ENABLED", "false").lower() in ("1", "true", "yes")
CLUSTER_ROLE = os.getenv("CLUSTER_ROLE", "solo")  # solo | master | worker
CLUSTER_MASTER_URL = os.getenv("CLUSTER_MASTER_URL", "")
CLUSTER_NODE_ID = os.getenv("CLUSTER_NODE_ID", "")  # set by start.sh from hardware.json
CLUSTER_MASTER_NODE_ID = os.getenv("CLUSTER_MASTER_NODE_ID", "")
CLUSTER_SWEEP_INTERVAL_S = int(os.getenv("CLUSTER_SWEEP_INTERVAL_S", "5"))
CLUSTER_HEARTBEAT_TIMEOUT_S = int(os.getenv("CLUSTER_HEARTBEAT_TIMEOUT_S", "15"))

# The EmbeddingRouter sends work to the GPU Embedding plugin itself; see
# backend/utils/gpu_embedding_plugin.py for when it does and why it falls back.
def is_gpu_embedding_plugin_enabled() -> bool:
    from backend.utils.gpu_embedding_plugin import plugin_enabled
    return plugin_enabled()

def is_gpu_embedding_service_available() -> bool:
    from backend.utils.embedding_router import get_embedding_router
    return get_embedding_router().plugin_gate().status()["in_use"]

GPU_EMBEDDING_SERVICE_URL = ""
GPU_EMBEDDING_TIMEOUT = 30
GPU_EMBEDDING_FALLBACK_ENABLED = True
