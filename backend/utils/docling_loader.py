"""Structure-aware document loading via Docling.

The previous PDF path (LlamaIndex PDFReader) yielded page text and nothing else.
Docling additionally recovers reading order, section headers and per-item page
provenance with bounding boxes, which is what makes a retrieved chunk citable
back to a location rather than just to a filename.

One LlamaDocument is emitted per page: fine enough to carry a page number and a
heading breadcrumb, coarse enough that the chunker downstream still has material
to work with.

Docling's own OCR stage is switched off explicitly. Its pipeline defaults to
running OCR on every PDF page when an engine is importable, which is a download
of OCR artifacts and a cost on every born-digital page. Born-digital PDFs are
read from the text layer. Pages that come back without text (scans, faxes) are
read afterwards by backend/utils/page_ocr.py, on the CPU, from model files that
ship inside the rapidocr wheel, and are marked as OCR in their metadata.

The PDF pipeline needs two models, layout and table structure. Left to itself
Docling fetches them from Hugging Face and asks huggingface.co for the
revision every time a converter is built, even when they are cached. Here they
are read only from this machine: Install (Settings > Knowledge) puts them in
the Hugging Face cache, and every converter is given an artifacts folder, so
Docling never resolves them online. Without them a PDF is not parsed here and
goes down the caller's fallback chain as plain text. DOCX and PPTX need no models.
"""

import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.utils import addon_packages

logger = logging.getLogger(__name__)

# Formats where recovering layout earns the extra cost. Plain text and markdown
# are handled by the lighter markdown-aware path instead.
SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".pptx"}

REPLACEMENT_CHAR = "�"

# What the PDF pipeline reads with the options below: the repos and revisions
# Docling's defaults name (layout: Heron on the transformers engine; tables:
# TableFormer in accurate mode), and the files it opens from each. Install
# fetches exactly these files. If a Docling upgrade changes its defaults, the
# PDF fails to load with the missing repo named, and the caller falls back.
# ``license`` is each repo's license tag, read 2026-12-02 (docling-models is
# tagged both CDLA-Permissive-2.0 and Apache-2.0).
PDF_MODELS = (
    {"repo_id": "docling-project/docling-layout-heron", "revision": "main",
     "license": "Apache-2.0",
     "files": ("config.json", "preprocessor_config.json", "model.safetensors")},
    {"repo_id": "docling-project/docling-models", "revision": "v2.3.0",
     "license": "CDLA-Permissive-2.0",
     "files": ("model_artifacts/tableformer/accurate/tm_config.json",
               "model_artifacts/tableformer/accurate/tableformer_accurate.safetensors")},
)
# Sum of the files above as they sit in the Hugging Face cache (Heron main at
# 8f39ad3c, TableFormer v2.3.0). Drives install progress and the size on the button.
INSTALL_BYTES = 384_428_156

_converter = None
# Worker-side GPU use. Measured 2026-12-02 on a 16 GB card: six PDFs (21 pages)
# parsed in 21.6 s on the CPU and 5.8 s on the GPU, where the layout and table
# models hold about 1.4 GB. The free-memory floor leaves room for the chat and
# embedding models beside them.
WORKER_GPU_MIN_FREE_MB = 4096
WORKER_IDLE_UNLOAD_SECONDS = 60
_converter_on_gpu = False
_convert_lock = threading.Lock()
_idle_timer: Optional[threading.Timer] = None
_last_used = 0.0
_missing_logged = False

_install_lock = threading.Lock()
_install: Dict[str, Any] = {"state": "idle", "progress": None,
                            "downloaded_gb": 0.0, "error": None}


def is_enabled() -> bool:
    return os.environ.get("GUAARDVARK_DOCLING_ENABLED", "true").lower() == "true"


def supports(file_extension: str) -> bool:
    return is_enabled() and file_extension.lower() in SUPPORTED_EXTENSIONS


def _repo_folder(repo_id: str) -> str:
    """The folder name Docling looks for under an artifacts path."""
    return repo_id.replace("/", "--")


def _has_files(folder: Path, model: Dict[str, Any]) -> bool:
    from backend.utils.model_file_integrity import file_complete
    return all(file_complete(folder / name) for name in model["files"])


def _own_artifacts_path() -> Optional[Path]:
    """DOCLING_ARTIFACTS_PATH, Docling's own setting, when someone has set it."""
    own = os.environ.get("DOCLING_ARTIFACTS_PATH", "").strip()
    return Path(own).expanduser() if own else None


def _links_dir() -> Path:
    """Where the installed snapshots are linked in the layout Docling expects."""
    try:
        from backend.config import CACHE_DIR
    except Exception:  # noqa: BLE001
        CACHE_DIR = str(Path(__file__).resolve().parents[2] / "data" / "cache")
    return Path(CACHE_DIR) / "docling_artifacts"


def _cached_snapshot(model: Dict[str, Any]) -> Optional[Path]:
    """The model's folder in the Hugging Face cache, or None. Never touches the network."""
    try:
        from huggingface_hub import snapshot_download
        folder = Path(snapshot_download(
            repo_id=model["repo_id"], revision=model["revision"],
            allow_patterns=list(model["files"]), local_files_only=True, token=False,
        ))
    except Exception:  # noqa: BLE001
        return None
    return folder if _has_files(folder, model) else None


def _link(link: Path, target: Path) -> None:
    """Point `link` at `target`, swapping out an older link atomically."""
    if link.is_symlink() and Path(os.readlink(link)) == target:
        return
    link.parent.mkdir(parents=True, exist_ok=True)
    tmp = link.with_name(f".{link.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    if tmp.is_symlink():
        tmp.unlink()
    os.symlink(target, tmp, target_is_directory=True)
    os.replace(tmp, link)


def is_installed() -> bool:
    """True when the PDF models and the libraries that run them are on this machine. Never touches the network."""
    if addon_packages.missing("docling"):
        return False
    own = _own_artifacts_path()
    if own is not None:
        return all(_has_files(own / _repo_folder(m["repo_id"]), m) for m in PDF_MODELS)
    return all(_cached_snapshot(m) is not None for m in PDF_MODELS)


def artifacts_path() -> Optional[Path]:
    """The folder the PDF pipeline reads its models from, or None when they are
    not installed. Never touches the network.

    DOCLING_ARTIFACTS_PATH is used as it stands. Otherwise the installed
    snapshots are linked into one folder under the cache dir, which is what
    Docling's artifacts_path expects (<folder>/<org>--<repo>/...).
    """
    own = _own_artifacts_path()
    if own is not None:
        return own if is_installed() else None
    folder = _links_dir()
    for model in PDF_MODELS:
        snapshot = _cached_snapshot(model)
        if snapshot is None:
            return None
        try:
            _link(folder / _repo_folder(model["repo_id"]), snapshot)
        except OSError as e:
            logger.warning("Docling: could not link %s into %s: %s", model["repo_id"], folder, e)
            return None
    return folder


def not_installed_reason() -> str:
    own = _own_artifacts_path()
    if own is not None:
        return (f"DOCLING_ARTIFACTS_PATH ({own}) does not hold the PDF layout models "
                f"({', '.join(m['repo_id'] for m in PDF_MODELS)}). Until it does, PDFs are "
                f"indexed as plain text, without sections or page numbers.")
    return (f"the PDF layout models ({', '.join(m['repo_id'] for m in PDF_MODELS)}, about "
            f"{INSTALL_BYTES / 1e9:.2f} GB) are not installed; install them in Settings > "
            f"Knowledge. Until then PDFs are indexed as plain text, without sections or "
            f"page numbers.")


def install_status() -> Dict[str, Any]:
    """For Settings > Knowledge: on or off, installed or not, and any install in progress."""
    with _install_lock:
        job = dict(_install)
    return {
        "enabled": is_enabled(),
        "model": ", ".join(f"{m['repo_id']}@{m['revision']}" for m in PDF_MODELS),
        "installed": is_installed(),
        "size_gb": round(INSTALL_BYTES / 1e9 + addon_packages.size_gb("docling"), 2),
        "libraries_gb": addon_packages.size_gb("docling"),
        "install": job,
    }


def license_entries():
    """``(entry, name)`` for the PDF models, as the gate hands them to model_license."""
    for model in PDF_MODELS:
        yield model, model["repo_id"]


def start_install() -> Dict[str, Any]:
    """Download the PDF models in the background. The only path that fetches them."""
    if is_installed():
        return install_status()
    start = False
    # install_status() takes the lock too, so it is called only once this block has released it.
    from backend.services import model_license
    blocked = model_license.first_block_reason(license_entries())
    if not blocked and _own_artifacts_path() is None:
        from backend.utils import network_access as na

        na.require(na.hugging_face_url(), "model-install")
        addon_packages.require_network("docling")
    with _install_lock:
        if _install["state"] != "running":
            if blocked:
                _install.update({"state": "failed", "progress": None, "error": blocked})
            elif _own_artifacts_path() is not None:
                _install.update({"state": "failed", "progress": None, "error": (
                    "DOCLING_ARTIFACTS_PATH is set, so the models are read from that folder "
                    "only. Put them there with Docling's own tools, or unset it and restart.")})
            else:
                _install.update({"state": "running", "progress": 0, "downloaded_gb": 0.0,
                                 "error": None, "started_at": time.time()})
                start = True
    if start:
        threading.Thread(target=_run_install, daemon=True, name="docling-models-install").start()
    return install_status()


def _run_install() -> None:
    stop = threading.Event()
    try:
        addon_packages.install("docling")
        # A small install has no huggingface_hub before the line above.
        from huggingface_hub import snapshot_download
        from backend.services.local_weights import hf_repo_cache_dir

        caches = [hf_repo_cache_dir(m["repo_id"]) for m in PDF_MODELS]

        def _bytes() -> int:
            n = 0
            for cache in caches:
                for root, _dirs, files in os.walk(cache):
                    for f in files:
                        path = os.path.join(root, f)
                        if os.path.islink(path):  # snapshots/ links to blobs/; count each file once
                            continue
                        try:
                            n += os.path.getsize(path)
                        except OSError:
                            pass
            return n

        baseline = _bytes()

        def _watch() -> None:
            while not stop.wait(1.0):
                done = max(0, _bytes() - baseline)
                with _install_lock:
                    if _install["state"] != "running":
                        return
                    _install["downloaded_gb"] = round(done / 1e9, 2)
                    _install["progress"] = min(99, int(100 * done / INSTALL_BYTES))

        threading.Thread(target=_watch, daemon=True, name="docling-models-install-progress").start()
        for model in PDF_MODELS:
            logger.info("Docling: installing %s@%s", model["repo_id"], model["revision"])
            snapshot_download(repo_id=model["repo_id"], revision=model["revision"],
                              allow_patterns=list(model["files"]), token=False)
        missing = [m["repo_id"] for m in PDF_MODELS if _cached_snapshot(m) is None]
        if missing:
            raise RuntimeError(f"the download finished without the files of {', '.join(missing)}")
        with _install_lock:
            _install.update({"state": "done", "progress": 100, "finished_at": time.time(),
                             "downloaded_gb": round(max(0, _bytes() - baseline) / 1e9, 2)})
        logger.info("Docling: PDF layout models installed")
    except Exception as e:  # noqa: BLE001 - every failure is a reason on the button
        logger.error("Docling models install failed: %s", e)
        with _install_lock:
            _install.update({"state": "failed", "error": f"{e.__class__.__name__}: {str(e)[:200]}",
                             "finished_at": time.time()})
    finally:
        stop.set()


def _in_worker() -> bool:
    return os.environ.get("CELERY_WORKER_MODE", "false").lower() == "true"


def _gpu_job_reason() -> Optional[str]:
    """Why a render or training job owns the card now, or None. Never raises."""
    try:
        from backend.utils.gpu_check import gpu_reserved_reason
        return gpu_reserved_reason()
    except Exception:  # noqa: BLE001
        return None


def _worker_may_use_gpu() -> bool:
    """True when a worker's converter should load on the GPU: there is one, no
    GPU job holds it, it has WORKER_GPU_MIN_FREE_MB free, and
    GUAARDVARK_DOCLING_WORKER_DEVICE is not "cpu"."""
    if os.environ.get("GUAARDVARK_DOCLING_WORKER_DEVICE", "").strip().lower() == "cpu":
        return False
    if _gpu_job_reason():
        return False
    try:
        from backend.services.gpu_resource_coordinator import get_available_vram, has_gpu
        if not has_gpu():
            return False
        info = get_available_vram()
        return bool(info.get("success")) and info.get("available_mb", 0) >= WORKER_GPU_MIN_FREE_MB
    except Exception:  # noqa: BLE001
        return False


def _release_when_idle() -> None:
    """After a conversion whose models may sit on the GPU, in a worker or the
    backend: unload them once WORKER_IDLE_UNLOAD_SECONDS pass with no further
    PDF."""
    global _idle_timer, _last_used
    _last_used = time.monotonic()
    if not _converter_on_gpu or (_idle_timer is not None and _idle_timer.is_alive()):
        return

    def check():
        global _idle_timer
        with _convert_lock:
            idle = time.monotonic() - _last_used
            if idle >= WORKER_IDLE_UNLOAD_SECONDS:
                _idle_timer = None
                unload()
                return
        _idle_timer = threading.Timer(WORKER_IDLE_UNLOAD_SECONDS - idle + 1, check)
        _idle_timer.daemon = True
        _idle_timer.start()

    _idle_timer = threading.Timer(WORKER_IDLE_UNLOAD_SECONDS, check)
    _idle_timer.daemon = True
    _idle_timer.start()


def _nvidia_gpu_present() -> bool:
    try:
        from backend.services.gpu_resource_coordinator import has_gpu
        return bool(has_gpu())
    except Exception:  # noqa: BLE001
        return False


def _get_converter():
    global _converter
    if _converter is None:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption

        pdf_options = PdfPipelineOptions()
        pdf_options.do_ocr = False  # see module docstring
        global _converter_on_gpu
        _converter_on_gpu = False
        if _in_worker():
            # A GPU job running in another process can only reclaim models in its
            # own process, so layout models left on the card by a worker's indexing
            # task held ~1.4GB until the worker restarted and kept the next image
            # batch from fitting. A worker therefore takes the card only when it
            # has room, and gives the models back once no PDF has come for a
            # while (_release_when_idle); otherwise they run on the CPU.
            if _worker_may_use_gpu():
                _converter_on_gpu = True
            else:
                from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
                pdf_options.accelerator_options = AcceleratorOptions(device=AcceleratorDevice.CPU)
        elif _gpu_job_reason():
            # Outside a worker the device stays docling's "auto", except while
            # a render or training job holds the card.
            from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
            pdf_options.accelerator_options = AcceleratorOptions(device=AcceleratorDevice.CPU)
        else:
            # "auto" resolves to CUDA on an NVIDIA card; nothing else released
            # these models in the backend, so the idle release covers them here too.
            _converter_on_gpu = _nvidia_gpu_present()
        # Always set: with no artifacts path Docling resolves its models on
        # huggingface.co. A PDF converted before Install then fails to find
        # them locally instead of downloading them.
        folder = _own_artifacts_path()
        if folder is None:
            folder = _links_dir()
            folder.mkdir(parents=True, exist_ok=True)
        pdf_options.artifacts_path = folder
        _converter = DocumentConverter(
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pdf_options)}
        )
    return _converter


def is_loaded() -> bool:
    return _converter is not None


def unload() -> bool:
    """Drop the converter and its GPU-resident layout/table models.

    docling's accelerator device defaults to "auto", which resolves to cuda here,
    so ingesting a PDF leaves ~0.5GB of layout + tableformer weights on the card
    for the life of the process. Nothing else releases them: the converter is a
    module global and docling caches its built pipelines internally
    (DocumentConverter.initialized_pipelines) with no eviction of its own.

    Returns True if something was released. Never raises.
    """
    global _converter
    if _converter is None:
        return False
    try:
        # The pipeline cache holds the model references; clearing the converter
        # alone would leave them alive inside docling.
        cache = getattr(_converter, "initialized_pipelines", None)
        if isinstance(cache, dict):
            cache.clear()
    except Exception as e:  # noqa: BLE001
        logger.debug("docling pipeline cache clear failed: %s", e)
    _converter = None
    try:
        import gc
        gc.collect()
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:  # noqa: BLE001
        pass
    logger.info("Docling converter unloaded")
    return True


def _heading_level(item, fallback: int) -> int:
    lvl = getattr(item, "level", None)
    return int(lvl) if isinstance(lvl, int) and lvl > 0 else fallback


def _table_text(item, doc) -> str:
    """The table as Markdown rows, without the padding that lines its columns up."""
    rows = item.export_to_markdown(doc=doc)
    return re.sub(r"-{4,}", "---", re.sub(r" {2,}", " ", rows)).strip()


def _holders(item, doc) -> set:
    """What the item sits inside, among "table" (whose rows already hold its words) and "figure"."""
    found = set()
    parent = getattr(item, "parent", None)
    while parent is not None:
        node = parent.resolve(doc)
        if hasattr(node, "export_to_dataframe"):
            found.add("table")
        elif str(getattr(node, "label", "") or "") in ("picture", "chart"):
            found.add("figure")
        parent = getattr(node, "parent", None)
    return found


# A page whose layout reading kept less than this share of the letters in the PDF's own text, figures aside, is
# taken from that text instead: a small page with a table is often read as one picture, which breaks up its rows.
# Running headers and footers, which the layout leaves out on purpose, stay well inside the share.
_MIN_KEPT = 0.6


def _pages_the_layout_lost(file_path: str, filename: str, pages: Dict[int, Dict[str, Any]]) -> Dict[int, str]:
    """The PDF's own text for the pages on which the layout models dropped much of it. Never raises."""
    if Path(file_path).suffix.lower() != ".pdf":
        return {}
    lost = {}
    try:
        from pypdf import PdfReader
        for page_no, page in enumerate(PdfReader(file_path).pages, start=1):
            own = page.extract_text() or ""
            letters = sum(c.isalnum() for c in own)
            if letters >= 40 and (pages.get(page_no) or {}).get("kept", 0) < _MIN_KEPT * letters:
                lost[page_no] = own.strip()
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not compare %s with its own text: %s: %s", filename, e.__class__.__name__, str(e)[:160])
    if lost:
        logger.info("%s: %d page(s) taken from the PDF's own text, the layout reading left most of it out",
                    filename, len(lost))
    return lost


def _ocr_textless_pages(file_path: str, filename: str, doc, pages: Dict[int, Dict[str, Any]]) -> Dict[int, str]:
    """OCR text for the PDF pages Docling found little or no text on.

    Covers the scanned pages inside an otherwise born-digital PDF (a signed
    page, an attached exhibit). A page keeps its Docling text when OCR reads
    less than is already there. Never raises: on any failure the pages stay as
    Docling left them.
    """
    if Path(file_path).suffix.lower() != ".pdf":
        return {}
    try:
        from backend.utils import page_ocr
        page_numbers = [int(n) for n in getattr(doc, "pages", {}) or {}]

        def _chars(page_no: int) -> int:
            lines = (pages.get(page_no) or {}).get("lines") or []
            return len("".join("".join(lines).split()))

        thin = [n for n in page_numbers if _chars(n) < page_ocr.MIN_TEXT_CHARS]
        if not thin:
            return {}
        why = page_ocr.unavailable_reason()
        if why:
            logger.warning("%s: %d page(s) without a text layer were not read: %s",
                           filename, len(thin), why)
            return {}
        texts = page_ocr.read_pdf_pages(file_path, thin)
        return {n: t for n, t in texts.items() if len("".join(t.split())) > _chars(n)}
    except Exception as e:  # noqa: BLE001
        logger.warning("OCR of text-less pages failed on %s: %s: %s",
                       filename, e.__class__.__name__, str(e)[:160])
        return {}


def load_documents(file_path: str, filename: str, LlamaDocument) -> Optional[List[Any]]:
    """Convert a document into one LlamaDocument per page.

    Returns None when Docling is unavailable or fails, so the caller can fall back
    to its existing reader rather than losing the file.
    """
    global _missing_logged
    if Path(file_path).suffix.lower() == ".pdf" and artifacts_path() is None:
        # Once per process at warning level; a folder of PDFs would otherwise
        # repeat the same advice for every file.
        log = logger.info if _missing_logged else logger.warning
        _missing_logged = True
        log("Docling skipped %s: %s", filename, not_installed_reason())
        return None
    cache_file = _parsed_cache_file(file_path)
    pages = _read_parsed_cache(cache_file)
    if pages is not None:
        logger.info("Docling result for %s read from cache (%d page(s))", filename, len(pages))
        return _page_documents(pages, file_path, filename, LlamaDocument)

    try:
        with _convert_lock:
            try:
                doc = _get_converter().convert(file_path).document
            finally:
                _release_when_idle()
    except Exception as e:
        logger.warning("Docling failed on %s (%s: %s) — falling back",
                       filename, e.__class__.__name__, str(e)[:160])
        return None

    pages: Dict[int, Dict[str, Any]] = {}
    heading_stack: List[tuple] = []  # (level, text)

    try:
        for item, depth in doc.iterate_items(traverse_pictures=True):
            label = str(getattr(item, "label", "") or "")
            is_table = hasattr(item, "export_to_dataframe")
            holders = _holders(item, doc)
            text = _table_text(item, doc) if is_table else (getattr(item, "text", "") or "").strip()
            if "table" in holders:
                text = ""
            prov = getattr(item, "prov", None)
            page_no = prov[0].page_no if prov else None

            if label == "section_header" and text:
                lvl = _heading_level(item, depth or 1)
                while heading_stack and heading_stack[-1][0] >= lvl:
                    heading_stack.pop()
                heading_stack.append((lvl, text))

            if not text:
                continue

            # DOCX and PPTX carry no page provenance. Bucketing those under a single
            # pageless key keeps one code path instead of two, and page_label is simply
            # omitted downstream rather than invented.
            bucket_key = page_no if page_no is not None else 0
            bucket = pages.setdefault(bucket_key, {"lines": [], "headings": None, "boxes": 0, "kept": 0})
            if "figure" not in holders:
                bucket["kept"] += sum(c.isalnum() for c in text)
            if bucket["headings"] is None:
                bucket["headings"] = " > ".join(h for _, h in heading_stack)
            if label == "section_header":
                bucket["lines"].append(f"\n## {text}")
            elif is_table:
                bucket["lines"].append(f"\n{text}\n")
            else:
                bucket["lines"].append(text)
            if prov and getattr(prov[0], "bbox", None) is not None:
                bucket["boxes"] += 1
    except Exception as e:
        logger.warning("Docling item walk failed on %s: %s — falling back", filename, e)
        return None

    for page_no, own in _pages_the_layout_lost(file_path, filename, pages).items():
        pages.setdefault(page_no, {"lines": [], "headings": None, "boxes": 0})["lines"] = [own]

    # Pages Docling found no text on are read by OCR once, here, and kept with
    # the parse so a cached file is not read again.
    for page_no, ocr_text in _ocr_textless_pages(file_path, filename, doc, pages).items():
        pages.setdefault(page_no, {"lines": [], "headings": None, "boxes": 0})["ocr_text"] = ocr_text

    _write_parsed_cache(cache_file, pages)
    return _page_documents(pages, file_path, filename, LlamaDocument)


# Raise when load_documents keeps something it left out before, so kept parses are read again.
_READING = 2


def _parsed_cache_file(file_path: str) -> Optional[Path]:
    """Where the parsed pages of this exact file are kept: named by the file's
    bytes, the Docling version and whether scanned pages can be read by OCR, so
    an edited file, an upgraded parser or OCR coming on is parsed again and a
    copy, a rename or a re-index is not.

    Parsing is the slow part of indexing a PDF: about a second a page with the
    layout models on the CPU, 142 s for one 152-page report, against one second
    to chunk and store it.
    """
    try:
        import hashlib
        from importlib.metadata import version
        from backend.config import CACHE_DIR
        digest = hashlib.sha256()
        with open(file_path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                digest.update(block)
        from backend.utils import page_ocr
        ocr = "off" if page_ocr.unavailable_reason() else "on"
        digest.update(f"docling {version('docling')} ocr={ocr} reading={_READING}".encode())
        return Path(CACHE_DIR) / "docling_parsed" / f"{digest.hexdigest()}.json.gz"
    except Exception as e:  # noqa: BLE001 - no cache is a slower parse, not a failure
        logger.debug("Docling cache unavailable for %s: %s", file_path, e)
        return None


def _read_parsed_cache(cache_file: Optional[Path]) -> Optional[Dict[int, Dict[str, Any]]]:
    if cache_file is None or not cache_file.is_file():
        return None
    try:
        import gzip
        import json
        with gzip.open(cache_file, "rt", encoding="utf-8") as fh:
            return {int(key): value for key, value in json.load(fh).items()}
    except Exception as e:  # noqa: BLE001
        logger.debug("Docling cache entry %s unreadable: %s", cache_file.name, e)
        return None


def _write_parsed_cache(cache_file: Optional[Path], pages: Dict[int, Dict[str, Any]]) -> None:
    if cache_file is None or not pages:
        return
    try:
        import gzip
        import json
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        partial = cache_file.with_suffix(f".{os.getpid()}.tmp")
        with gzip.open(partial, "wt", encoding="utf-8") as fh:
            json.dump(pages, fh)
        os.replace(partial, cache_file)
    except Exception as e:  # noqa: BLE001
        logger.debug("Docling cache entry not written: %s", e)


def _page_documents(pages: Dict[int, Dict[str, Any]], file_path: str, filename: str, LlamaDocument) -> List[Any]:
    """One LlamaDocument per parsed page."""
    documents = []
    ocr_pages = 0
    for bucket_key in sorted(pages):
        bucket = pages[bucket_key]
        if bucket.get("ocr_text"):
            from backend.utils import page_ocr
            meta = page_ocr.page_metadata(filename, file_path, bucket_key)
            if bucket.get("headings"):
                meta["heading_path"] = bucket["headings"]
            documents.append(LlamaDocument(text=bucket["ocr_text"], metadata=meta))
            ocr_pages += 1
            continue
        text = "\n".join(bucket["lines"]).strip()
        if not text:
            continue
        bad = text.count(REPLACEMENT_CHAR)
        meta = {
            "source_filename": filename,
            "file_path": str(file_path),
            "parsed_by": "docling",
            "has_positions": bucket["boxes"] > 0,
            "positioned_items": bucket["boxes"],
        }
        if bucket_key:
            meta["page_label"] = str(bucket_key)
        if bucket["headings"]:
            meta["heading_path"] = bucket["headings"]
        if bad:
            # The glyph is already U+FFFD by the time it reaches us -- the mapping is
            # lost in the PDF's font encoding, so it cannot be repaired, only declared.
            # Guessing the original ligature would be fabrication.
            meta["text_quality"] = "degraded"
            meta["replacement_chars"] = bad
        documents.append(LlamaDocument(text=text, metadata=meta))

    if not documents:
        logger.warning("Docling extracted no text from %s", filename)
        return None

    degraded = sum(d.metadata.get("replacement_chars", 0) for d in documents)
    logger.info(
        "Docling parsed %s: %d page(s), positions=%s%s%s",
        filename, len(documents),
        any(d.metadata.get("has_positions") for d in documents),
        f", {degraded} undecodable char(s)" if degraded else "",
        f", {ocr_pages} page(s) read by OCR" if ocr_pages else "",
    )
    return documents
