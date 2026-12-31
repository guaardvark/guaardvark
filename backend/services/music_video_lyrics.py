"""The words of an uploaded song, with when each is sung.

Whisper misses most of a song when it is given the whole mix or left to find
the voice itself. Given the separated lead vocal one sung phrase at a time
(the spans music_video_performance.vocal_activity finds), it returns nearly
every line. Measured 2026-12-04 on a 4:12 ballad's vocal stem, CPU int8:
large-v3-turbo returned all 19 phrases in 38 s; with its own voice detection
over the whole stem it stopped at 2:49 and dropped a third of the lines.

Speech models are never downloaded here: the best one already installed is
used, and a machine with none makes its video without timed words.
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Optional, Sequence

logger = logging.getLogger(__name__)

# Best first. medium.en misheard more of the same stem ("Beds singing in the
# sick of my trees") but kept every phrase.
MODELS = ("large-v3-turbo", "large-v3", "medium.en", "medium", "small.en", "small")
PHRASE_PAD_S = 0.3
SAMPLE_RATE = 16000
NOTE = ("Each cut's `sung_here` holds the words sung while it plays. Let a shot picture what its words say "
        "(a tree with birds for a line about birds in a tree); never show the words as text.")


def installed_model() -> Optional[str]:
    from backend.utils.faster_whisper_utils import is_model_installed
    for name in MODELS:
        try:
            if is_model_installed(name):
                return name
        except Exception:  # noqa: BLE001 - an unreadable cache is "not installed"
            logger.debug("speech model check failed for %s", name, exc_info=True)
    return None


def transcribe(stem_path: str, spans: list) -> Optional[dict]:
    """``{"model", "words": [[start_s, end_s, word], ...]}`` for the vocal
    stem, or None when no speech model is installed. Runs on the CPU, so it
    never competes with a render for the card."""
    model_name = installed_model()
    if not model_name or not spans:
        return None
    from faster_whisper import WhisperModel
    from backend.utils.faster_whisper_utils import decode_audio
    audio = decode_audio(stem_path, sampling_rate=SAMPLE_RATE)
    model = WhisperModel(model_name, device="cpu", compute_type="int8", local_files_only=True)
    words = []
    for start, end in spans:
        a = max(0.0, float(start) - PHRASE_PAD_S)
        piece = audio[int(a * SAMPLE_RATE):int((float(end) + PHRASE_PAD_S) * SAMPLE_RATE)]
        if len(piece) < SAMPLE_RATE // 4:
            continue
        segments, _info = model.transcribe(piece, beam_size=5, word_timestamps=True, vad_filter=False,
                                           condition_on_previous_text=False)
        for segment in segments:
            for w in segment.words or []:
                text = (w.word or "").strip()
                if text:
                    words.append([round(a + float(w.start), 2), round(a + float(w.end), 2), text])
    del model
    return {"model": model_name, "words": words}


def words_between(words: list, start: float, end: float) -> str:
    """The words whose middle falls inside [start, end), in order."""
    out = []
    for item in words or []:
        try:
            a, b, text = float(item[0]), float(item[1]), str(item[2])
        except (TypeError, ValueError, IndexError):
            continue
        if start <= (a + b) / 2.0 < end:
            out.append(text)
    return " ".join(out)


def with_sung_words(plan: list, words: list) -> list:
    """Copy of ``plan`` with ``sung`` on each cut that has words sung in it."""
    out = []
    for c in plan:
        c = dict(c)
        start, end = float(c.get("start_s", c.get("start", 0.0))), float(c.get("end_s", c.get("end", 0.0)))
        sung = words_between(words, start, end)
        if sung:
            c["sung"] = sung
        else:
            c.pop("sung", None)
        out.append(c)
    return out


def full_text(words: list) -> str:
    return " ".join(str(w[2]) for w in words or [] if len(w) > 2)


# Lyrics the person pasted are the known words; what Whisper heard gives their
# times. The two are matched word by word after folding case and punctuation.
MAX_LYRICS_CHARS = 20000
# Below this share of pasted words found in what was heard, the lyrics are
# taken to be for another song and the heard words stand. Unmeasured on real
# pairs yet: half is where a wrong song's common words ("the", "you") stop.
MIN_LYRICS_MATCH = 0.5
# A pasted word nobody heard is given a time only when the gap it falls in
# leaves it between these many seconds; otherwise its time is not guessed.
_GAP_WORD_S = (0.08, 1.5)


def _fold(word: str) -> str:
    return "".join(ch for ch in str(word).lower() if ch.isalnum())


def lyric_words(lyrics: Optional[str]) -> list:
    """The sung words of pasted lyrics, in order: section tags and stage notes
    dropped (music_video_performance.lyric_lines), punctuation kept on the word."""
    from backend.services.music_video_performance import lyric_lines
    return [w for line in lyric_lines(lyrics) for w in line.split() if _fold(w)]


def align_lyrics(heard: list, lyrics: Optional[str]) -> Optional[dict]:
    """Pasted lyrics timed by the words Whisper heard on the vocal stem.

    Returns ``{"words": [[start_s, end_s, word], ...], "match": share of the
    pasted words found in what was heard}``, or None when there are no lyrics
    or too few of them were heard (MIN_LYRICS_MATCH). A pasted word that was
    heard takes that word's time; a run that was misheard shares the misheard
    run's time evenly; a word that falls in a silent gap is timed only when
    the gap fits it. Heard words the lyrics do not have stay as heard: lyrics
    are often pasted with a chorus written once and sung three times."""
    import difflib

    known = lyric_words(lyrics)
    timed = []
    for item in heard or []:
        try:
            timed.append((float(item[0]), float(item[1]), str(item[2])))
        except (TypeError, ValueError, IndexError):
            continue
    if not known or not timed:
        return None
    a = [_fold(w[2]) for w in timed]
    b = [_fold(w) for w in known]
    matcher = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    matched = sum(block.size for block in matcher.get_matching_blocks())
    match = matched / float(len(b))
    if match < MIN_LYRICS_MATCH:
        return None

    def spread(words: list, start: float, end: float) -> list:
        step = (end - start) / len(words)
        return [[round(start + i * step, 2), round(start + (i + 1) * step, 2), w] for i, w in enumerate(words)]

    out = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            out.extend([round(timed[i1 + k][0], 2), round(timed[i1 + k][1], 2), known[j1 + k]] for k in range(j2 - j1))
        elif tag == "replace":
            out.extend(spread(known[j1:j2], timed[i1][0], timed[i2 - 1][1]))
        elif tag == "delete":
            out.extend([round(w[0], 2), round(w[1], 2), w[2]] for w in timed[i1:i2])
        elif tag == "insert":
            before = timed[i1 - 1][1] if i1 > 0 else None
            after = timed[i1][0] if i1 < len(timed) else None
            if before is None or after is None:
                continue
            per_word = (after - before) / (j2 - j1)
            if _GAP_WORD_S[0] <= per_word <= _GAP_WORD_S[1]:
                out.extend(spread(known[j1:j2], before, after))
    out.sort(key=lambda w: w[0])
    return {"words": out, "match": round(match, 2)}


def with_lyrics(sung: Optional[dict], lyrics: Optional[str]) -> Optional[dict]:
    """``sung`` (what transcribe returned, or an earlier result of this) with
    its words replaced by the pasted lyrics' timing when they align. The heard
    words are kept under ``heard`` so other lyrics, or none, can be applied later."""
    if not sung:
        return sung
    heard = sung.get("heard") or sung.get("words") or []
    out = {k: v for k, v in sung.items() if k not in ("lyrics_match", "heard")}
    out["words"] = heard
    aligned = align_lyrics(heard, lyrics) if (lyrics or "").strip() else None
    if aligned:
        out.update(words=aligned["words"], heard=heard, lyrics_match=aligned["match"])
    return out


# Below this likeness between a span's heard words and a run of written lines,
# the heard words stand for that span. Unmeasured on real pairs: the same half
# MIN_LYRICS_MATCH uses; on the one song checked, a line heard with one wrong
# word in five scored 0.8.
LINE_MATCH_MIN = 0.5
# One sung phrase is matched against at most this many consecutive written lines.
MAX_LINES_PER_SPAN = 3


def lines_in_spans(lyrics: Optional[str], heard: list, spans: list, *, pad_s: float = PHRASE_PAD_S) -> list:
    """The written line sung in each span of a vocal, for spans that have heard words.

    One row per such span: ``{"span": [start_s, end_s] (padded by ``pad_s``),
    "text", "source": "lyrics" | "heard", "match"}``. A span's heard words are
    those whose middle lies in the padded span. With lyrics, the run of 1 to
    MAX_LINES_PER_SPAN consecutive written lines most like those words gives
    the text when it reaches LINE_MATCH_MIN; among equally good runs the first
    one at or after where the previous span's run ended wins, then the
    earliest. Otherwise the heard words are the text. Unlike align_lyrics this
    judges each span alone, so it works when only part of a song was heard,
    and a line may be used by several spans (a chorus written once)."""
    import difflib

    from backend.services.music_video_performance import lyric_lines

    timed = []
    for item in heard or []:
        try:
            timed.append(((float(item[0]) + float(item[1])) / 2.0, str(item[2])))
        except (TypeError, ValueError, IndexError):
            continue
    lines = [(line, [f for f in (_fold(w) for w in line.split()) if f]) for line in lyric_lines(lyrics)]
    lines = [(line, folded) for line, folded in lines if folded]

    rows = []
    reached = 0
    for span in spans or []:
        try:
            start, end = max(0.0, float(span[0]) - pad_s), float(span[1]) + pad_s
        except (TypeError, ValueError, IndexError):
            continue
        words = [text for middle, text in timed if start <= middle < end]
        if not words:
            continue
        a = [f for f in (_fold(w) for w in words) if f]
        best = None  # (score, first line, line count)
        if a:
            for first in range(len(lines)):
                for count in range(1, min(MAX_LINES_PER_SPAN, len(lines) - first) + 1):
                    b = [f for _line, folded in lines[first:first + count] for f in folded]
                    score = difflib.SequenceMatcher(a=a, b=b, autojunk=False).ratio()
                    if best is None or score > best[0] or (score == best[0] and best[1] < reached <= first):
                        best = (score, first, count)
        row = {"span": [round(start, 3), round(end, 3)], "text": " ".join(words), "source": "heard",
               "match": round(best[0], 3) if best else 0.0}
        if best and best[0] >= LINE_MATCH_MIN:
            _score, first, count = best
            row.update(text=" ".join(line for line, _folded in lines[first:first + count]), source="lyrics")
            reached = first + count
        rows.append(row)
    return rows


# Letter timing. The wav2vec2 English file that Wan S2V installs carries a
# letter head (CTC over ALIGN_VOCAB); with torchaudio's forced_align it places
# each letter of a known line inside the span the line is sung in.
ALIGN_MODEL = "wav2vec2-large-english"
ALIGN_FILE = "wav2vec2_large_english_fp16.safetensors"
# The order of the file's letter head, confirmed by decoding English with it.
ALIGN_VOCAB = ("<pad>", "<s>", "</s>", "<unk>", "|", "'", "-") + tuple("abcdefghijklmnopqrstuvwxyz")
ALIGN_HOP = 320  # samples per emission frame: 20 ms at 16 kHz
ALIGN_MIN_PIECE_S = 0.25
ALIGN_TIMEOUT_S = 60
ALIGN_TIMEOUT_PER_LINE_S = 15
_USAGE = "usage: python -m backend.services.music_video_lyrics align  (job as JSON on stdin: stem, weights, lines)"


class AlignerUnavailable(RuntimeError):
    """The letter aligner cannot run on this install; the message says why."""


def words_from_letters(letters: list) -> list:
    """``[[word, first start, last end, mean score], ...]`` from timed letters
    ``[[char, start_s, end_s, score], ...]`` with a ``"|"`` row between words."""
    words, current = [], []
    for row in list(letters or []) + [["|", 0.0, 0.0, 0.0]]:
        if row[0] != "|":
            current.append(row)
        elif current:
            words.append(["".join(str(c[0]) for c in current), current[0][1], current[-1][2],
                          round(sum(float(c[3]) for c in current) / len(current), 2)])
            current = []
    return words


def _aligner_weights() -> tuple:
    """(entry name, path of the aligner's weights file) from the model registry."""
    from backend.services import video_model_registry
    entry = video_model_registry.VIDEO_MODEL_REGISTRY[ALIGN_MODEL]
    return entry.get("name") or ALIGN_MODEL, Path(video_model_registry.resolve_entry_dir(entry)) / ALIGN_FILE


def aligner_unavailable_reason() -> Optional[str]:
    """None when letter timing can run here, else a sentence a person can act on."""
    from backend.utils.model_file_integrity import file_complete
    name, weights = _aligner_weights()
    if not file_complete(weights):
        return f"Word timing reads the voice with {name}, which is not installed. Install it from Manage Video Models."
    if importlib.util.find_spec("torchaudio") is None:
        return "Word timing needs torchaudio, which this install does not have."
    return None


def align_letters(stem_path: str, lines: list, weights_path: str) -> dict:
    """Each letter of each line placed in the vocal stem, on the CPU.

    ``lines`` are ``[start_s, end_s, text]``: a written line and the span it is
    sung in. Returns ``{"frame_ms": 20, "lines": [{"span": [a, b], "text",
    "greedy" (what the model reads in the span with no text given), "words":
    [[word, start_s, end_s, score]], "letters": [[char, start_s, end_s,
    score]]}]}``, times on the stem's clock. A line that cannot be aligned (no
    words, a span under ALIGN_MIN_PIECE_S, more letters than the span has
    frames) comes back with empty ``words`` and ``letters`` and an ``error``
    sentence; the other lines are still aligned. Raises AlignerUnavailable when
    the weights file or torchaudio cannot do this. Loads a model of about
    0.63 GB: call it through letter_times, not in a worker process."""
    from safetensors.torch import load_file

    state = load_file(weights_path)
    head = state.get("lm_head.weight")
    if head is None or tuple(head.shape) != (len(ALIGN_VOCAB), 1024):
        raise AlignerUnavailable(f"{Path(weights_path).name} has no letter head, so it cannot time words.")

    import torch
    import torchaudio.functional as taf
    if not hasattr(taf, "forced_align") or not hasattr(taf, "merge_tokens"):
        raise AlignerUnavailable("Word timing needs a torchaudio with forced_align, which this install does not have.")
    import librosa
    from transformers import Wav2Vec2Config, Wav2Vec2ForCTC

    torch.set_num_threads(min(4, os.cpu_count() or 1))
    config = Wav2Vec2Config(vocab_size=len(ALIGN_VOCAB), hidden_size=1024, num_hidden_layers=24,
                            num_attention_heads=16, intermediate_size=4096, feat_extract_norm="layer",
                            conv_bias=True, do_stable_layer_norm=True, num_conv_pos_embeddings=128,
                            num_conv_pos_embedding_groups=16, mask_time_prob=0.0, layerdrop=0.0)
    model = Wav2Vec2ForCTC(config)
    # The file stores the positional convolution's weight norm under its older names.
    renames = (("pos_conv_embed.conv.weight_g", "pos_conv_embed.conv.parametrizations.weight.original0"),
               ("pos_conv_embed.conv.weight_v", "pos_conv_embed.conv.parametrizations.weight.original1"))
    tensors = {}
    for key, value in state.items():
        for old, new in renames:
            key = key.replace(old, new)
        tensors[key] = value.float()
    del state
    missing = list(model.load_state_dict(tensors, strict=False).missing_keys)
    del tensors
    if missing:
        raise AlignerUnavailable(f"{Path(weights_path).name} lacks weights the letter aligner needs ({missing[0]}).")
    model.eval()

    # librosa, not faster_whisper's decoder: the letter times were measured with it.
    audio = librosa.load(stem_path, sr=SAMPLE_RATE, mono=True)[0]
    index = {ch: i for i, ch in enumerate(ALIGN_VOCAB)}
    out = {"frame_ms": ALIGN_HOP * 1000 // SAMPLE_RATE, "lines": []}
    for line in lines or []:
        try:
            a, b, text = max(0.0, float(line[0])), float(line[1]), str(line[2])
        except (TypeError, ValueError, IndexError):
            continue
        row = {"span": [round(a, 2), round(b, 2)], "text": text, "greedy": "", "words": [], "letters": []}
        out["lines"].append(row)
        words = re.findall(r"[a-z']+", text.lower())
        piece = audio[int(a * SAMPLE_RATE):int(b * SAMPLE_RATE)]
        if not words:
            row["error"] = "This line has no words to time."
            continue
        if len(piece) < int(ALIGN_MIN_PIECE_S * SAMPLE_RATE):
            row["error"] = "The span this line is sung in is too short to time."
            continue
        x = torch.tensor((piece - piece.mean()) / (piece.std() + 1e-7))[None]
        with torch.no_grad():
            logp = torch.log_softmax(model(x).logits, -1)
        row["greedy"] = "".join(ALIGN_VOCAB[i] for i in torch.unique_consecutive(logp[0].argmax(-1)).tolist()
                                if i != 0).replace("|", " ").strip()
        chars = "|".join(words)
        if len(chars) > logp.shape[1]:
            row["error"] = "This line has more letters than its span has room for."
            continue
        ids = torch.tensor([[index[c] for c in chars]])
        try:
            path, scores = taf.forced_align(logp, ids, blank=0)
        except RuntimeError as exc:  # repeated letters need a frame between them, so the count check can pass and this fail
            row["error"] = f"This line could not be placed in its span ({exc})."
            continue
        spans = taf.merge_tokens(path[0], scores[0].exp())
        letters = [[c, round(a + s.start * ALIGN_HOP / SAMPLE_RATE, 2), round(a + s.end * ALIGN_HOP / SAMPLE_RATE, 2),
                    round(float(s.score), 2)] for c, s in zip(chars, spans)]
        row["words"] = words_from_letters(letters)
        row["letters"] = [letter for letter in letters if letter[0] != "|"]
    return out


# Measured 2026-12-23 on a 6-core CPU under load: load 3.5 to 4.1 s, 1.7 to
# 2.6 s per sung line, peak resident memory 4,015,316 kB. That is within 2
# percent of the main Celery worker's per-child cap (4,096,000 kB,
# start_celery.sh), which is why this never runs inside a worker process. Its
# consonant times stood 10 to 120 ms from the s and t bursts in the audio at
# six points, where Whisper's word starts at line openings were 280 to 310 ms
# early.
def letter_times(stem_path: str, lines: list) -> Optional[dict]:
    """align_letters run in a child process on the CPU; None when the aligner
    is not installed (aligner_unavailable_reason says why) or the child fails."""
    reason = aligner_unavailable_reason()
    if reason:
        logger.info("letter timing skipped: %s", reason)
        return None
    lines = list(lines or [])
    job = {"stem": str(stem_path), "weights": str(_aligner_weights()[1]), "lines": lines}
    env = dict(os.environ, CUDA_VISIBLE_DEVICES="", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    try:
        done = subprocess.run([sys.executable, "-m", "backend.services.music_video_lyrics", "align"],
                              input=json.dumps(job), capture_output=True, text=True, env=env,
                              cwd=str(Path(__file__).resolve().parents[2]),
                              timeout=ALIGN_TIMEOUT_S + ALIGN_TIMEOUT_PER_LINE_S * len(lines))
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("letter timing did not finish: %s", exc)
        return None
    result = None
    for text in reversed(done.stdout.splitlines()):
        try:
            result = json.loads(text)
            break
        except ValueError:
            continue
    if done.returncode != 0 or not isinstance(result, dict) or "lines" not in result:
        logger.warning("letter timing failed (exit %s): %s", done.returncode,
                       (result or {}).get("error") if isinstance(result, dict) and result.get("error")
                       else (done.stderr or "")[-800:])
        return None
    return result


def _main(argv: Sequence[str]) -> int:
    if list(argv) != ["align"]:
        print(_USAGE, file=sys.stderr)
        return 2
    job = json.loads(sys.stdin.read())
    try:
        result = align_letters(job["stem"], job.get("lines") or [], job["weights"])
    except AlignerUnavailable as exc:
        print(json.dumps({"error": str(exc)}))
        return 3
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
