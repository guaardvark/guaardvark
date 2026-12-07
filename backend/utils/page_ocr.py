"""OCR for PDF pages that carry no text layer (scans, faxes, photographed pages).

The engine is RapidOCR on ONNX Runtime, on the CPU. It is already in the
environment as a dependency of Docling, and its three model files (detector,
orientation classifier, recogniser, about 32 MB together) ship inside the
wheel, so reading a scanned page needs no download and no GPU. The models are
handed to the engine by path: with a path given RapidOCR never reaches for its
download code, and when a file is missing OCR is reported unavailable instead.

Pages are rendered with pypdfium2 (also a Docling dependency) and read one at
a time. The recogniser returns text boxes; they are put back into lines here,
allowing for the page being scanned slightly crooked, so a table row stays one
line with its columns apart.

OCR text is a reading, not the document. Every page produced here is marked in
its metadata (`extraction_method: "ocr"`, `text_quality: "ocr"`) so a consumer
can tell it from text taken out of a born-digital file.
"""

import logging
import math
import os
import threading
import time
from pathlib import Path
from statistics import median
from typing import Any, Callable, Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)

# The files the engine is given, as named inside the rapidocr wheel.
_MODEL_FILES = {
    "Det": "PP-OCRv6_det_small.onnx",
    "Cls": "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
    "Rec": "PP-OCRv6_rec_small.onnx",
}

# Pixels on the long side of a rendered page: a letter page at 200 dpi. Of
# 1600 to 3300 this read the most fields on clean, faxed and badly copied test
# scans; the engine rescales larger pages itself, so more only costs time.
_RENDER_LONG_SIDE = 2200

# A page with less text-layer content than this is treated as an image of a
# page. Scans often carry a few stamped characters (a Bates number, a fax
# header) that would otherwise pass for a text page.
MIN_TEXT_CHARS = 40

# Shown to whoever reads OCR passages through the knowledge tools.
OCR_NOTE = ("Passages marked OCR were read from a scanned page image. Characters can be misread "
            "or a line missed: check amounts, dates, codes and names against the original page "
            "before relying on them.")

_engine = None
_engine_lock = threading.Lock()
_unavailable_logged = False


def is_enabled() -> bool:
    return os.environ.get("GUAARDVARK_PDF_OCR", "true").lower() == "true"


def _model_paths() -> Optional[Dict[str, Path]]:
    """Where the packaged models sit, or None when any is missing. No network."""
    try:
        import importlib.util
        spec = importlib.util.find_spec("rapidocr")
    except Exception:  # noqa: BLE001
        return None
    if spec is None or not spec.origin:
        return None
    folder = Path(spec.origin).parent / "models"
    paths = {key: folder / name for key, name in _MODEL_FILES.items()}
    if all(p.is_file() and p.stat().st_size > 0 for p in paths.values()):
        return paths
    return None


def unavailable_reason() -> Optional[str]:
    """Why scanned pages cannot be read here, or None when they can."""
    if not is_enabled():
        return "OCR is switched off (GUAARDVARK_PDF_OCR=false)"
    try:
        import importlib.util
        for module in ("rapidocr", "onnxruntime", "pypdfium2"):
            if importlib.util.find_spec(module) is None:
                return f"the {module} package is not installed"
    except Exception as e:  # noqa: BLE001
        return f"{e.__class__.__name__}: {e}"
    if _model_paths() is None:
        return "the OCR model files are missing from the rapidocr package"
    return None


def is_available() -> bool:
    return unavailable_reason() is None


def engine_label() -> str:
    try:
        from importlib.metadata import version
        return f"rapidocr {version('rapidocr')}"
    except Exception:  # noqa: BLE001
        return "rapidocr"


def _get_engine():
    global _engine
    with _engine_lock:
        if _engine is None:
            paths = _model_paths()
            if paths is None:
                raise RuntimeError("the OCR model files are missing from the rapidocr package")
            from rapidocr import RapidOCR
            params: Dict[str, Any] = {f"{key}.model_path": str(path) for key, path in paths.items()}
            params["Global.log_level"] = "warning"
            threads = os.environ.get("GUAARDVARK_OCR_THREADS", "").strip()
            if threads.isdigit() and int(threads) > 0:
                params["EngineConfig.onnxruntime.intra_op_num_threads"] = int(threads)
            _engine = RapidOCR(params=params)
        return _engine


def is_loaded() -> bool:
    return _engine is not None


def unload() -> bool:
    """Drop the engine and its models (about 150 MB of RAM). Never raises."""
    global _engine
    with _engine_lock:
        if _engine is None:
            return False
        _engine = None
    return True


def _lines_from_boxes(boxes, texts) -> str:
    """Rebuild reading lines from detected text boxes.

    Each box is four corner points (top-left, top-right, bottom-right,
    bottom-left). The engine returns them roughly top to bottom, but two cells
    of one table row come back as separate entries, and on a crooked scan a
    row's right end sits lower or higher than its left. The page's skew is
    taken from the long boxes and removed before boxes are grouped into lines.
    """
    items = []
    for box, text in zip(boxes, texts):
        text = (text or "").strip()
        if not text:
            continue
        (x0, y0), (x1, y1), (x2, y2), (x3, y3) = [(float(p[0]), float(p[1])) for p in box]
        width = math.hypot(x1 - x0, y1 - y0)
        height = (math.hypot(x3 - x0, y3 - y0) + math.hypot(x2 - x1, y2 - y1)) / 2
        items.append({"text": text, "cx": (x0 + x1 + x2 + x3) / 4, "cy": (y0 + y1 + y2 + y3) / 4,
                      "w": width, "h": max(height, 1.0), "angle": math.atan2(y1 - y0, x1 - x0)})
    if not items:
        return ""

    long_boxes = [i["angle"] for i in items if i["w"] > 4 * i["h"]]
    skew = median(long_boxes) if long_boxes else 0.0
    if abs(skew) > math.radians(15):  # not a skew; leave sideways text alone
        skew = 0.0
    cos, sin = math.cos(-skew), math.sin(-skew)
    for i in items:
        i["x"] = i["cx"] * cos - i["cy"] * sin
        i["y"] = i["cx"] * sin + i["cy"] * cos

    items.sort(key=lambda i: i["y"])
    lines: List[List[dict]] = []
    for item in items:
        if lines:
            last = lines[-1]
            line_y = sum(i["y"] for i in last) / len(last)
            line_h = median(i["h"] for i in last)
            if abs(item["y"] - line_y) < 0.5 * min(line_h, item["h"]):
                last.append(item)
                continue
        lines.append([item])

    out = []
    for line in lines:
        line.sort(key=lambda i: i["x"])
        parts = [line[0]["text"]]
        for prev, cur in zip(line, line[1:]):
            gap = (cur["x"] - cur["w"] / 2) - (prev["x"] + prev["w"] / 2)
            parts.append("   " if gap > 1.5 * prev["h"] else " ")
            parts.append(cur["text"])
        out.append("".join(parts))
    return "\n".join(out)


def read_image(image) -> str:
    """Text of one page image (a numpy array, PIL image or file path)."""
    try:
        from PIL import Image
        if isinstance(image, Image.Image):
            import numpy as np
            # The engine takes arrays in OpenCV's channel order.
            image = np.asarray(image.convert("RGB"))[:, :, ::-1]
    except ImportError:
        pass
    result = _get_engine()(image)
    boxes, texts = getattr(result, "boxes", None), getattr(result, "txts", None)
    if boxes is None or texts is None or len(texts) == 0:
        return ""
    return _lines_from_boxes(boxes, texts)


def text_layer_chars(file_path: str) -> Optional[Dict[int, int]]:
    """Characters of text layer on each page (1-based), ignoring whitespace.
    None when the file cannot be opened."""
    try:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(file_path)
    except Exception as e:  # noqa: BLE001
        logger.debug("page_ocr: cannot open %s: %s", file_path, e)
        return None
    counts: Dict[int, int] = {}
    try:
        for index in range(len(pdf)):
            page = pdf[index]
            try:
                textpage = page.get_textpage()
                try:
                    counts[index + 1] = len("".join(textpage.get_text_range().split()))
                finally:
                    textpage.close()
            except Exception:  # noqa: BLE001 - an unreadable page counts as no text
                counts[index + 1] = 0
            finally:
                page.close()
    finally:
        pdf.close()
    return counts


def read_pdf_pages(file_path: str, page_numbers: Iterable[int],
                   on_page: Optional[Callable[[int, int], None]] = None) -> Dict[int, str]:
    """OCR the given pages (1-based) of a PDF. Returns {page: text} for pages
    where text was found. A page that fails is logged and skipped."""
    wanted = sorted(set(int(p) for p in page_numbers))
    if not wanted:
        return {}
    import pypdfium2 as pdfium
    results: Dict[int, str] = {}
    started = time.time()
    pdf = pdfium.PdfDocument(file_path)
    try:
        total = len(pdf)
        for done, page_no in enumerate(wanted, 1):
            if not 1 <= page_no <= total:
                continue
            try:
                page = pdf[page_no - 1]
                try:
                    width, height = page.get_size()  # points
                    scale = _RENDER_LONG_SIDE / max(width, height, 1.0)
                    bitmap = page.render(scale=scale)
                    try:
                        image = bitmap.to_pil()
                    finally:
                        bitmap.close()
                finally:
                    page.close()
                text = read_image(image).strip()
                if text:
                    results[page_no] = text
            except Exception as e:  # noqa: BLE001
                logger.warning("OCR failed on page %d of %s: %s: %s", page_no,
                               os.path.basename(file_path), e.__class__.__name__, str(e)[:160])
            if on_page is not None:
                try:
                    on_page(done, len(wanted))
                except Exception:  # noqa: BLE001
                    pass
            if done % 25 == 0:
                logger.info("OCR %s: %d of %d page(s), %.0fs", os.path.basename(file_path),
                            done, len(wanted), time.time() - started)
    finally:
        pdf.close()
    return results


def page_metadata(filename: str, file_path: str, page_no: int) -> Dict[str, Any]:
    return {
        "source_filename": filename,
        "file_path": str(file_path),
        "parsed_by": "ocr",
        "extraction_method": "ocr",
        "ocr_engine": engine_label(),
        "text_quality": "ocr",
        "page_label": str(page_no),
        "has_positions": False,
    }


def load_scanned_pdf(file_path: str, filename: str, LlamaDocument) -> Optional[List[Any]]:
    """One LlamaDocument per page for a PDF that is scanned images throughout.

    Returns None when the file has a text layer worth reading (the ordinary
    readers handle it), when OCR is unavailable, or when OCR finds nothing.
    """
    global _unavailable_logged
    counts = text_layer_chars(file_path)
    if not counts or max(counts.values()) >= MIN_TEXT_CHARS:
        return None
    why = unavailable_reason()
    if why:
        log = logger.info if _unavailable_logged else logger.warning
        _unavailable_logged = True
        log("%s has no text layer and was not read: %s", filename, why)
        return None
    started = time.time()
    try:
        texts = read_pdf_pages(file_path, counts.keys())
    except Exception as e:  # noqa: BLE001
        logger.warning("OCR failed on %s: %s: %s", filename, e.__class__.__name__, str(e)[:160])
        return None
    if not texts:
        logger.warning("OCR found no text on the %d page(s) of %s", len(counts), filename)
        return None
    logger.info("OCR read %s: text on %d of %d page(s) in %.1fs",
                filename, len(texts), len(counts), time.time() - started)
    return [LlamaDocument(text=texts[p], metadata=page_metadata(filename, file_path, p))
            for p in sorted(texts)]
