"""
Faster-Whisper transcription utility.

Uses CTranslate2-based faster-whisper for ~4x faster transcription
vs whisper.cpp subprocess calls. Models are cached globally to avoid
reload overhead on each request.

Safe import: if faster-whisper is not installed, this module loads
but functions raise ImportError on use.

Loading never downloads. Weights reach the Hugging Face cache only through
install_model(), which the voice model Install calls; a missing model raises
SpeechModelMissing, whose message is what the voice clients show.
"""

import os
import re
import time
import logging
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

try:
    from faster_whisper import WhisperModel
    from faster_whisper.utils import download_model
    FASTER_WHISPER_AVAILABLE = True
except ImportError:
    FASTER_WHISPER_AVAILABLE = False
    WhisperModel = None
    download_model = None

SPEECH_MODEL_MISSING_MESSAGE = "Install the speech model to use voice"

# Global cache for the loaded model
_whisper_model = None
_current_model_size = None
# Set when CTranslate2 could not run on the card here (its CUDA libraries, such
# as libcublas.so.12, are missing); every later load in this process then uses
# the CPU.
_cuda_unusable: Optional[str] = None
_cuda12_blas_tried = False


def _preload_cuda12_blas() -> None:
    """Load the nvidia-cublas-cu12 wheel's libraries before CTranslate2 asks for them.

    CTranslate2 is built against CUDA 12 and opens libcublas.so.12 by name at
    run time. A CUDA 13 torch brings only libcublas.so.13, so on those installs
    scripts/install_pytorch.sh adds the CUDA 12 wheel; its folder is not on the
    loader's search path, so the libraries are loaded here by full path and
    CTranslate2's own dlopen then finds them already in memory. Once per process;
    without the wheel nothing changes and the CPU fallback below still applies.
    """
    global _cuda12_blas_tried
    if _cuda12_blas_tried:
        return
    _cuda12_blas_tried = True
    import ctypes
    import importlib.util
    try:
        spec = importlib.util.find_spec("nvidia")
    except (ImportError, ValueError):
        return
    for base in (spec.submodule_search_locations or []) if spec else []:
        lib_dir = os.path.join(base, "cublas", "lib")
        if not os.path.exists(os.path.join(lib_dir, "libcublas.so.12")):
            continue
        try:
            for name in ("libcublasLt.so.12", "libcublas.so.12"):
                ctypes.CDLL(os.path.join(lib_dir, name), mode=ctypes.RTLD_GLOBAL)
        except OSError as e:
            logger.warning("faster-whisper: could not load CUDA 12 cuBLAS from %s (%s)", lib_dir, e)
        return


class SpeechModelMissing(RuntimeError):
    """The weights for a model size are not on this machine."""

    def __init__(self, model_size: str):
        super().__init__(SPEECH_MODEL_MISSING_MESSAGE)
        self.model_size = model_size


def local_model_path(model_size: str) -> Optional[str]:
    """Folder holding the complete weights for model_size, or None. No network."""
    if not FASTER_WHISPER_AVAILABLE:
        return None
    try:
        path = download_model(model_size, local_files_only=True)
    except FileNotFoundError:
        # huggingface_hub's LocalEntryNotFoundError (nothing cached) and
        # IncompleteSnapshotError (an interrupted download) are both this.
        return None
    if not os.path.isfile(os.path.join(path, "model.bin")):
        return None
    return path


def is_model_installed(model_size: str) -> bool:
    return local_model_path(model_size) is not None


def install_model(model_size: str) -> str:
    """Download the weights for model_size into the Hugging Face cache.

    The only call in this module that reaches the network. It belongs behind
    a visible Install; transcription paths use get_faster_whisper_model().
    The Whisper repos are public, so no stored Hugging Face token is sent.
    """
    if not FASTER_WHISPER_AVAILABLE:
        raise ImportError("faster-whisper is not installed. Run: pip install faster-whisper")
    return download_model(model_size, use_auth_token=False)


def weights_cache_dir(model_size: str) -> Optional[str]:
    """Hugging Face cache folder install_model() writes model_size into, or None.

    Only used to show download progress, so an unknown layout returns None
    rather than raising.
    """
    try:
        from faster_whisper.utils import _MODELS
        from huggingface_hub import constants
    except ImportError:
        return None
    repo_id = _MODELS.get(model_size)
    if not repo_id:
        return None
    return os.path.join(constants.HF_HUB_CACHE, "models--" + repo_id.replace("/", "--"))


def pick_device() -> str:
    """CUDA only when the card has room to spare; otherwise CPU.

    Speech models load in this process, outside the GPU orchestrator's
    admission, so they follow the reranker's rule (utils/reranker.py): take
    the card only above a free-VRAM floor and leave it to image and video jobs
    otherwise. Decided per load; unload() releases the choice. The
    GUAARDVARK_WHISPER_DEVICE environment variable ("cpu", "cuda") overrides.
    """
    forced = os.environ.get("GUAARDVARK_WHISPER_DEVICE", "").strip().lower()
    if forced in ("cpu", "cuda"):
        return forced
    if _cuda_unusable:
        return "cpu"
    try:
        from backend.utils.backend_http import in_mcp_process
        # Memory held by the MCP process is invisible to the backend's GPU admission.
        if in_mcp_process():
            return "cpu"
    except ImportError:
        pass
    # Not while a render or training job holds the card: the free memory read
    # below is what that job has not taken yet. tiny.en on the CPU still answers
    # a voice turn in well under a second.
    try:
        from backend.utils.gpu_check import gpu_reserved_reason
        held = gpu_reserved_reason()
    except Exception:  # noqa: BLE001
        held = None
    if held:
        logger.info("faster-whisper: %s, loading on CPU", held)
        return "cpu"
    # Chosen as a margin, not measured: the tiny.en weights are about 75 MB.
    floor_mb = int(os.environ.get("GUAARDVARK_WHISPER_MIN_VRAM_MB", "2000"))
    try:
        from backend.services.gpu_resource_coordinator import get_available_vram, has_gpu
        if not has_gpu():
            return "cpu"
        info = get_available_vram()
        if info.get("success") and info.get("available_mb", 0) >= floor_mb:
            return "cuda"
        logger.info(
            "faster-whisper: %s MB free < %s MB floor, loading on CPU",
            info.get("available_mb"), floor_mb,
        )
        return "cpu"
    except Exception as e:  # noqa: BLE001
        logger.debug("faster-whisper device probe failed (%s); using CPU", e)
        return "cpu"


def get_faster_whisper_model(
    model_size: str = "tiny.en",
    device: Optional[str] = None,
    compute_type: str = "int8"
) -> "WhisperModel":
    """Get or create a cached faster-whisper model instance.

    `device` None lets pick_device() choose against the card's free memory.
    """
    global _whisper_model, _current_model_size

    if not FASTER_WHISPER_AVAILABLE:
        raise ImportError("faster-whisper is not installed. Run: pip install faster-whisper")

    if _whisper_model is not None and _current_model_size == model_size:
        _idle.touch()
        return _whisper_model

    if local_model_path(model_size) is None:
        raise SpeechModelMissing(model_size)

    if device is None:
        device = pick_device()
    if device == "cuda":
        _preload_cuda12_blas()
    logger.info(f"Loading faster-whisper model '{model_size}' (device={device}, compute_type={compute_type})")
    start = time.time()

    try:
        model = WhisperModel(model_size, device=device, compute_type=compute_type,
                             local_files_only=True)
    except Exception:
        if compute_type != "int8":
            logger.info("Falling back to compute_type='int8'")
            model = WhisperModel(model_size, device=device, compute_type="int8",
                                 local_files_only=True)
        else:
            raise

    _whisper_model = model
    _current_model_size = model_size
    logger.info(f"Loaded faster-whisper '{model_size}' in {time.time() - start:.2f}s")
    if device == "cuda":
        _idle.arm()
    return model


def is_loaded() -> bool:
    return _whisper_model is not None


def runs_on_cpu() -> bool:
    """Would the next transcription run on the CPU?

    The loaded model's device when one is loaded, otherwise what pick_device()
    would choose right now.
    """
    model = _whisper_model
    if model is not None:
        return getattr(model.model, "device", "cpu") != "cuda"
    return pick_device() == "cpu"


def _release_idle() -> Optional[bool]:
    """For the idle timer. Keep ready holds the speech model on purpose and
    would load it again within its next pass, so it stays while that is on."""
    try:
        from backend.services.chat_keep_ready import keep_ready_on
        if keep_ready_on():
            return None
    except Exception:  # noqa: BLE001
        pass
    return True if unload() else None


from backend.utils.idle_release import IdleRelease  # noqa: E402

# A model on the GPU leaves after GUAARDVARK_GPU_IDLE_TIMEOUT (300 s) without a
# transcription, whether or not this process runs the GPU orchestrator.
_idle = IdleRelease("faster-whisper", _release_idle)


def unload() -> bool:
    """Release the cached model. Returns True if something was released.

    A model loaded on CUDA keeps an encoder/decoder and a cuBLAS workspace on
    the card until this runs; the GPU orchestrator calls it when a render needs
    the memory, and the next transcription re-decides the device. Never raises.
    """
    global _whisper_model, _current_model_size
    if _whisper_model is None:
        return False
    _whisper_model = None
    _current_model_size = None
    try:
        import gc
        gc.collect()
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:  # noqa: BLE001
        pass
    logger.info("faster-whisper model unloaded")
    return True


def decode_audio(input_file, sampling_rate: int = 16000):
    """Decode audio to mono float32 at ``sampling_rate``, as
    faster_whisper.audio.decode_audio does. faster-whisper 1.2.1 opens the
    file with ``metadata_errors=``, which PyAV 19 removed from ``av.open``, so
    its decoder raises TypeError there; this one works with PyAV 18 and 19.
    """
    import gc
    import io
    import itertools

    import av
    import numpy as np

    resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=sampling_rate)
    raw = io.BytesIO()
    dtype = None

    def frames_of(container):
        iterator = iter(container.decode(audio=0))
        while True:
            try:
                frame = next(iterator)
            except StopIteration:
                return
            except av.error.InvalidDataError:
                continue
            frame.pts = None  # Ignore timestamp checks, as faster-whisper does.
            yield frame

    def grouped(frames, num_samples=500000):
        fifo = av.audio.fifo.AudioFifo()
        for frame in frames:
            fifo.write(frame)
            if fifo.samples >= num_samples:
                yield fifo.read()
        if fifo.samples > 0:
            yield fifo.read()

    with av.open(input_file, mode="r") as container:
        # None flushes the resampler.
        for frame in itertools.chain(grouped(frames_of(container)), [None]):
            for out in resampler.resample(frame):
                array = out.to_ndarray()
                dtype = array.dtype
                raw.write(array)

    # PyAV's resampler holds memory until a collection (faster-whisper #390).
    del resampler
    gc.collect()
    if dtype is None:
        return np.zeros(0, dtype=np.float32)
    return np.frombuffer(raw.getbuffer(), dtype=dtype).astype(np.float32) / 32768.0


# What Whisper writes over silence or room noise: credits from the subtitled
# video it learned from. Said on purpose, none of these is a question for a chat.
_SILENCE_PHRASES = frozenset({
    "次回予告", "ご視聴ありがとうございました", "チャンネル登録よろしくお願いします",
    "字幕由amaraorg社区提供", "thankyouforwatching", "thanksforwatching",
    "subtitlesbytheamaraorgcommunity", "pleasesubscribetomychannel",
})


def _compact(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.lower())


def _spoken(segment) -> bool:
    """False for a segment Whisper itself rates as probably silence and is
    unsure of: the words were made up, not heard (Whisper's own test)."""
    no_speech = getattr(segment, "no_speech_prob", 0.0) or 0.0
    logprob = getattr(segment, "avg_logprob", 0.0) or 0.0
    return not (no_speech > 0.6 and logprob < -1.0)


def heard_words(segments) -> str:
    """The text of the segments that were speech, or "" when all that came
    back is a known silence phrase."""
    text = " ".join(segment.text for segment in segments if _spoken(segment)).strip()
    if text and _compact(text) in _SILENCE_PHRASES:
        logger.info("Speech-to-text heard only noise (%r); nothing passed on", text)
        return ""
    return text


def transcribe_audio_faster(audio_input, model_size: str = "tiny.en") -> Tuple[str, float]:
    """Transcribe an audio file or numpy array using faster-whisper.

    Args:
        audio_input: Path to audio file (WAV, MP3, etc.) or numpy array of audio data
        model_size: Whisper model size (tiny.en, base, small, etc.)

    Returns:
        Tuple of (transcribed_text, processing_time_seconds)
    """
    global _cuda_unusable
    model = get_faster_whisper_model(model_size=model_size)
    start = time.time()
    if isinstance(audio_input, (str, bytes)) or hasattr(audio_input, "read"):
        # A path or file: decode here, since faster-whisper's own decoder fails
        # under PyAV 19 (see decode_audio).
        import io
        audio_input = decode_audio(io.BytesIO(audio_input) if isinstance(audio_input, bytes) else audio_input)

    def run(m):
        segments, _info = m.transcribe(
            audio_input,
            beam_size=5,
            vad_filter=True,
            vad_parameters=dict(min_silence_duration_ms=500),
        )
        # Segments are lazy: the card is first used here.
        return heard_words(segments)

    try:
        text = run(model)
    except RuntimeError as e:
        # CTranslate2 loads a CUDA model without its CUDA libraries and fails
        # on the first encode. Fall back to the CPU for this process.
        if getattr(model.model, "device", "") != "cuda" or not any(
            word in str(e).lower() for word in ("libcublas", "libcudnn", "cuda")
        ):
            raise
        _cuda_unusable = str(e)
        logger.warning("faster-whisper cannot use the GPU here (%s); speech-to-text runs on the CPU", e)
        unload()
        model = get_faster_whisper_model(model_size=model_size, device="cpu")
        text = run(model)
    duration = time.time() - start

    return text.strip(), duration
