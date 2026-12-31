"""Declared facts about models, kept apart from the logic that reads them.

Everything here is data. The resolver in ``model_capability_resolver`` decides
how to combine it; nothing in this file decides anything. Keeping the two apart
is what makes "declare the limit in data, next to the thing it constrains"
structurally true rather than aspirational — a new model family is a row here,
not a branch in a call site.

Nothing in this file is consulted while Ollama can answer for itself. Ollama's
``/api/show`` knows what a model can do; these tables cover the two things it
cannot tell us (what coordinate convention a vision model emits) and the one
case where it is unavailable (Ollama down).
"""
from __future__ import annotations

# ---------------------------------------------------------------------------
# Vision, by name — the LAST resort
# ---------------------------------------------------------------------------
# Used only when Ollama cannot be reached. Name inference is wrong often enough
# to be dangerous: this box has `VladimirGav/gemma4-26b-16GB-VRAM-Uncensored`,
# which every name-based rule in the codebase called a vision model and which
# has no vision tower at all — sending it an image earns an Ollama 400. It also
# has `qwen3.5:9b` and `ornith-1.5:9b`, both genuinely multimodal and both
# missed by the older pattern lists. So: a hint for a degraded mode, never a
# source of truth.
VISION_NAME_FALLBACK = (
    "gemma4", "gemma-4", "qwen3-vl", "qwen2.5vl", "qwen2-vl", "qwen3.5", "qwen3.6",
    "llava", "bakllava", "moondream", "minicpm-v", "llama3.2-vision", "granite-vision",
    "pixtral", "molmo", "cogvlm", "internvl", "phi-vision", "deepseek-vl", "ministral-3",
    "devstral", "muse-glimmer", "ornith",
)

# ---------------------------------------------------------------------------
# Coordinate conventions, by architecture family
# ---------------------------------------------------------------------------
# `order`      "yx" for Google-style box_2d [y1,x1,y2,x2], "xy" for [x1,y1,x2,y2]
# `grid`       the value coordinates are normalised to, or None for raw pixels
# `confidence` how much we trust it; anything below 0.9 wants a probe run
#
# Only families actually measured on this project appear here. A family that is
# absent is not assumed — it falls through to the prompt contract (see the
# resolver) with low confidence, which is honest about being a guess and is
# still strictly better than the silent "xy" default it replaces.
# ---------------------------------------------------------------------------
# Request dialects
# ---------------------------------------------------------------------------
# A convention is not only how to READ a model's numbers; it is how to ASK.
# ministral-3:14b answers "[]" (not visible) to the Google box_2d request and
# answers a plain point request at ~140px. A model can look unable to point
# when it has merely been asked in a foreign dialect. Each style here is the
# exact prompt the servo sends, the shape it expects back, and whether the
# numbers come normalised to a grid or in raw pixels of the image sent.
#
# google_box2d's prompt is the servo's historical string VERBATIM. gemma4:e4b's
# path must stay byte-identical, and a test pins that.
COORD_STYLES = {
    "google_box2d": {
        "shape": "box", "grid": 1000, "orders": ("yx", "xy"),
        "prompt": (
            "Detect the {target}. Reply with ONLY a JSON list "
            '[{{"box_2d": [y1, x1, y2, x2], "label": "{target}"}}] '
            "with coordinates normalized to 1000. If the target is not visible, "
            "reply with an empty list []."
        ),
    },
    "qwen_bbox2d_abs": {
        "shape": "box", "grid": None, "orders": ("xy", "yx"),
        "prompt": (
            "Locate the {target} in the image. Reply with ONLY a JSON list "
            '[{{"bbox_2d": [x1, y1, x2, y2], "label": "{target}"}}] '
            "using absolute pixel coordinates of this image. If the target is not "
            "visible, reply with an empty list []."
        ),
    },
    "point_xy_abs": {
        "shape": "point", "grid": None, "orders": ("xy",),
        "prompt": (
            "Where is the {target}? Reply with ONLY JSON "
            '{{"x": <pixels from the left edge>, "y": <pixels from the top edge>}} '
            "giving the centre of the {target} in absolute pixels of this image. "
            "If it is not visible, reply with {{}}."
        ),
    },
    "point_xy_norm": {
        "shape": "point", "grid": 1000, "orders": ("xy",),
        "prompt": (
            "Where is the {target}? Reply with ONLY JSON "
            '{{"x": <0-1000>, "y": <0-1000>}} giving the centre of the {target} '
            "normalized to a 1000x1000 grid, x from the left edge, y from the top. "
            "If it is not visible, reply with {{}}."
        ),
    },
}
DEFAULT_STYLE = "google_box2d"


def decision_point_field(style: str, order: str) -> tuple:
    """(schema fragment, rule) asking a sighted model, inside its decision, where
    it sees the target it is clicking, in the same dialect it points in."""
    st = COORD_STYLES.get(style) or COORD_STYLES[DEFAULT_STYLE]
    if st["shape"] == "box":
        key = "box_2d" if style == "google_box2d" else "bbox_2d"
        corners = "[y1, x1, y2, x2]" if order == "yx" else "[x1, y1, x2, y2]"
        scale = ("normalized to 1000" if st["grid"]
                 else "in absolute pixels of this screenshot")
        return (f'"{key}": {corners}, ',
                f"{key} = {corners} {scale}, drawn tight around the thing you are clicking")
    scale = ("on a 0-1000 grid" if st["grid"]
             else "in absolute pixels of this screenshot")
    return ('"x": 0, "y": 0, ', f"x and y = the centre of the thing you are clicking, {scale}")


def style_overlay(style: str, order: str) -> dict:
    """A vision_config overlay that pins one dialect and one axis order."""
    st = COORD_STYLES[style]
    return {"coord_style": style, "coord_order": order,
            "internal_width": st["grid"] or 0}


# ---------------------------------------------------------------------------
# Coordinate conventions, by architecture family
# ---------------------------------------------------------------------------
# `style`      which request dialect (COORD_STYLES key)
# `order`      "yx" for Google-style box_2d [y1,x1,y2,x2], "xy" otherwise
# `grid`       normalisation denominator, None for raw pixels
# `confidence` below MEASURED_CONFIDENCE the resolver treats it as a guess
# `min_num_predict`     token budget the anchor call needs to finish answering
# `think_uncontrollable` Ollama's think:false is ignored for this family, so the
#                        budget must cover the thinking too (declared limit, in
#                        data, next to the family it constrains)
#
# Only families measured on this project appear. An absent family falls through
# to the prompt contract with low confidence, which is honest about being a
# guess and still better than the silent "xy" it replaced.
FAMILY_COORD_DEFAULTS = {
    "gemma4": {
        "style": "google_box2d", "order": "yx", "grid": 1000, "normalised": True,
        "confidence": 0.95, "min_num_predict": 128,
        "note": ("Google box_2d, [y1,x1,y2,x2] normalised to 1000. Matches the "
                 "measured, shipping gemma4:e4b row and Google's own published "
                 "notebook. Two years of this project's servo data sit on it."),
    },
    "qwen35": {
        "style": "google_box2d", "order": "xy", "grid": 1000, "normalised": True,
        "confidence": 0.9, "min_num_predict": 128,
        "note": ("Answers the Google-style request but in [x1,y1,x2,y2] order. "
                 "Probed on qwen3.5:9b 2026-09-22: read as xy, median error 15px; "
                 "read as yx, 345px. This is why an untested model looks like a bad "
                 "model — and why qwen3.5:9b, which out-points gemma4:e4b by a "
                 "factor of four, went unfound."),
    },
    "qwen3vl": {
        "style": "qwen_bbox2d_abs", "order": "xy", "grid": None, "normalised": False,
        "confidence": 0.5, "min_num_predict": 1024, "think_uncontrollable": True,
        "note": ("Native dialect is bbox_2d in absolute pixels. The only installed tag "
                 "(qwen3-vl:8b-thinking-q8_0) ignores think:false and spends the whole "
                 "budget thinking: done_reason=length at 256/512/1024 (2026-09-22). "
                 "Half its answers truncate and the rest miss by hundreds of pixels. "
                 "Confidence stays below the measured bar until a non-thinking tag is "
                 "probed."),
    },
}

# ---------------------------------------------------------------------------
# Models that Ollama does not serve
# ---------------------------------------------------------------------------
# An MCP client driving the screen, or a hosted model, has no /api/show. Declare
# it here or the resolver treats it as unknown and refuses to click, which is
# the correct default for something we know nothing about.
EXTERNAL_MODEL_ROWS: dict = {}

# ---------------------------------------------------------------------------
# Pointing accuracy that ships with the code
# ---------------------------------------------------------------------------
# A fresh clone has no measurement store, so every eye was "unmeasured" and a
# model that cannot point was trusted to. The stock chat model, gemma4:e2b,
# lands clicks a median 255px from the target. These rows let a fresh clone
# rank eyes on evidence. A local measurement for the same model always wins.
#
# Each row holds only for the exact build it was measured on: `digest` is the
# prefix of the Ollama manifest digest from /api/tags, and a tag whose installed
# digest differs (re-pulled, re-quantised, a Modelfile variant) is treated as
# unmeasured rather than assumed to point the same. A tag whose build changed
# upstream maps to a list of rows, one per build; a row measured another way
# carries its own `source`.
SHIPPED_ACCURACY_SCREEN = "1000x1000"
SHIPPED_ACCURACY_SOURCE = (
    "eye_bakeoff --mode anchor, 2026-09-24: 30 targets on two 1000x1000 vision "
    "trainer boards (six frames of five labelled dots), each model read in its own "
    "axis order, calibration off. Median distance from the dot centre; a hit is "
    "within the dot's 26px radius."
)
HOLDOUT_ACCURACY_SOURCE = (
    "eye_bakeoff --mode anchor, 2026-11-07: 40 targets on the 1000x1000 "
    "20260922_012610_holdout board, calibration off. Median distance from the "
    "dot centre; a hit is within the dot's 26px radius."
)
SHIPPED_EYE_ACCURACY = {
    "gemma4:e2b": {"digest": "7fbdbf8f5e45", "median_px": 255.0, "median_x": 34.0,
                   "median_y": 254.0, "hit_rate": 0.07, "n": 30},
    "gemma4:e4b": {"digest": "c6eb396dbd59", "median_px": 48.8, "median_x": 23.0,
                   "median_y": 38.0, "hit_rate": 0.13, "n": 30},
    "gemma4:latest": {"digest": "c6eb396dbd59", "median_px": 48.8, "median_x": 23.0,
                      "median_y": 38.0, "hit_rate": 0.13, "n": 30},
    "gemma4:12b": [
        {"digest": "4eb23ef187e2", "median_px": 5.8, "median_x": 3.0,
         "median_y": 4.0, "hit_rate": 1.0, "n": 30},
        # The build Ollama serves for this tag since 2026-11-07: X still lands,
        # Y lands about 75px above the target. The 4eb23ef187e2 build read
        # 6.9px / 40 of 40 on this same board. Its Y answers come in two
        # scales (most at ~0.79x, some unscaled, mostly low on the board), so
        # a linear calibration still misses 13 of these 40.
        {"digest": "6114515d63c1", "median_px": 75.5, "median_x": 3.0,
         "median_y": 75.5, "hit_rate": 0.03, "n": 40, "source": HOLDOUT_ACCURACY_SOURCE},
    ],
    "qwen3.5:9b": {"digest": "6488c96fa5fa", "median_px": 14.4, "median_x": 7.0,
                   "median_y": 8.0, "hit_rate": 0.73, "n": 30},
    "qwen3.6:27b-q4_K_M": {"digest": "3a40c32f1450", "median_px": 2.2, "median_x": 1.0,
                           "median_y": 1.0, "hit_rate": 0.93, "n": 30},
}

# How often each eye answers the correction loop's question right on both axes
# (a red ring 60px left/right/above/below of a labelled dot, or on it; 25
# probes on one trainer frame; eye_bakeoff --judge, 2026-09-24). Pointing and
# judging are separate skills: gemma4:e4b misses dots by ~50px yet judges 25
# of 25, which is why the loop can walk its clicks onto a target. Same
# digest binding as the accuracy rows.
SHIPPED_JUDGE_SOURCE = (
    "eye_bakeoff --judge, 2026-09-24: 25 probes on one 1000x1000 vision trainer "
    "frame (five labelled dots x five marker offsets), both axes right / probes."
)
SHIPPED_EYE_JUDGE = {
    "gemma4:e2b": {"digest": "7fbdbf8f5e45", "both_rate": 0.76, "n": 25, "ms_median": 174},
    "gemma4:e4b": {"digest": "c6eb396dbd59", "both_rate": 1.0, "n": 25, "ms_median": 259},
    "gemma4:latest": {"digest": "c6eb396dbd59", "both_rate": 1.0, "n": 25, "ms_median": 259},
    "gemma4:12b": [
        {"digest": "4eb23ef187e2", "both_rate": 1.0, "n": 25, "ms_median": 461},
        {"digest": "6114515d63c1", "both_rate": 0.84, "n": 25, "ms_median": 290,
         "source": "eye_bakeoff --judge, 2026-11-07: 25 probes on the first frame of the "
                   "20260922_012610_holdout board, both axes right / probes."},
    ],
    "qwen3.5:9b": {"digest": "6488c96fa5fa", "both_rate": 0.96, "n": 25, "ms_median": 492},
    "qwen3.6:27b-q4_K_M": {"digest": "3a40c32f1450", "both_rate": 1.0, "n": 25, "ms_median": 2956},
    "minicpm-v4.6:latest": {"digest": "e95583acac77", "both_rate": 0.2, "n": 25, "ms_median": 5137},
    "moondream:latest": {"digest": "55fc3abd3867", "both_rate": 0.0, "n": 25, "ms_median": 1817},
    "granite3.2-vision:latest": {"digest": "3be41a661804", "both_rate": 0.0, "n": 25, "ms_median": 553},
    "llava-phi3:latest": {"digest": "c7edd7b87593", "both_rate": 0.0, "n": 25, "ms_median": 313},
}

# The model offered for install when a picture arrives and no installed model
# can read one. gemma4:e4b: the smallest model in SHIPPED_EYE_JUDGE that judged
# 25 of 25, and the eye the screen agent already falls back to
# (servo_knowledge_store._DEFAULT_VISION_CONFIG).
INSTALL_VISION_MODEL = "gemma4:e4b"

# The correction loop runs only for an eye measured to judge at least this
# well; an unmeasured eye still runs it. At 0.76 gemma4:e2b's loop left its
# clicks where they were (median 237px before and after, 30 targets); at
# 0.96-1.0 the loop roughly doubled hits for gemma4:e4b.
EYE_JUDGE_MIN_BOTH_RATE = 0.9

# When a model that can see points this badly, and an installed model points
# well, the user's model keeps deciding and the good pointer does the looking
# (split mode, the path a blind model already takes). Measured on the same
# boards: at 49px gemma4:e4b hit 4 of 30 dots, at 14px qwen3.5:9b hit 22, so
# 40px is where a model stops being able to press a typical control. 24px is
# the vision trainer's dot diameter, the bar an eye must clear to be lent.
# GUAARDVARK_EYE_BORROW=0 keeps every sighted model looking for itself.
EYE_BORROW_NATIVE_WORSE_THAN_PX = 40.0
EYE_BORROW_EYE_AT_MOST_PX = 24.0


# ---------------------------------------------------------------------------
# Name rules used by ollama_resource_manager
# ---------------------------------------------------------------------------
# Regexes over the lower-cased tag. Each decides something Ollama can answer
# for itself; they cover a server that is not answering yet and unit tests
# that never reach one. They are kept as they were: where they disagree with
# Ollama or with each other, model_capabilities records both answers.
#
# Families that reason in Ollama's hidden ``thinking`` channel. A match wins
# over /api/show (model_supports_thinking), so think:false is sent to these even
# when Ollama does not list "thinking". What thinking cost when left on:
#   * gemma4 12B, chat, 2026-09-06: 1,163 tokens / ~40 s for a 554-char reply
#     against 183 tokens / ~10 s for an 858-char reply with thinking off.
#   * gemma4 12B, summarisation (raptor_service): ~45x slower, shorter output.
#   * qwen3.5 9B, structured extraction: 2-4k reasoning tokens per call, enough
#     to blow a 120 s request timeout.
THINKING_NAME_PATTERNS = [
    r'deepseek-r1', r'thinking', r'gemma[\-_]?4', r'qwen3',
]
# A tag matching one of these is never a thinking model by name, whatever
# THINKING_NAME_PATTERNS says: qwen3-embedding:4b matched r'qwen3' and was
# counted as a thinker (Ollama lists it as embedding only, 2026-09-26).
THINKING_NAME_EXCLUDE_PATTERNS = [
    r'embed', r'rerank',
]

# Architectures (Ollama's details.family) whose thinking Ollama cannot turn off:
# think:false is ignored and the model reasons anyway, out of the same num_predict
# as the answer. The value is the level sent instead when thinking is meant to be
# off, the least the architecture takes; the caller budgets for the reasoning.
# gpt-oss:20b on Ollama 0.40.6, 2026-10-19, five document questions replayed with
# chat's own system prompt: think:false still reasoned 457-1,417 characters a
# reply (167-425 tokens out); "low" reasoned 28-344 (47-167 tokens), same answers.
# At a 1,024-token budget think:false left 15 of 30 replies empty.
THINK_OFF_LEVEL_BY_ARCH = {
    "gptoss": "low",
}

# ---------------------------------------------------------------------------
# The chat model while rendering (render_time_chat)
# ---------------------------------------------------------------------------
# While a render or training job holds the GPU, chat answers with a small model
# on the CPU with thinking off. Only a model measured to answer without
# reasoning when sent think:false is offered for that: one that reasons anyway
# spends its reply budget thinking at CPU speed. Keys are a full tag, or a name
# without a tag for every tag of it; the full tag wins. A model missing here
# that Ollama lists as thinking is not offered; one Ollama does not list as
# thinking has nothing to turn off and is.
#
# Measured CPU-only (num_gpu 0, think:false, Ollama 0.40.17, Ryzen 7 9800X3D),
# 2026-11-25: characters of reasoning in a 200-token reply to "In two
# sentences, what is a LoRA in image generation?".
THINK_FALSE_HONOURED = {
    "gemma4": True,        # e2b, e4b, 12b: 0 characters
    "qwen3.5:4b": True,    # 0 characters
    "bonsai-2:4b": True,   # 0 characters
    "lfm3:1.7b": True,     # 0 characters
    "lfm3-vl:2b": True,    # 0 characters
    "qwen3-vl": False,     # 4b: 939 characters and no answer; /no_think ignored too
}

# Models that pass every other check and still do not answer chat here, by
# name without a tag. Same runs, with chat's own 9,380-character system prompt.
RENDER_TIME_NOT_OFFERED = {
    # Ollama turns its replies into native tool calls although the request
    # offers no tools, so chat's default tool format receives an empty answer:
    # 3 of 3 (lfm3-vl:2b) and 2 of 3 (lfm3:1.7b) questions came back empty.
    "lfm3": "answers arrive as native tool calls, empty in chat",
    "lfm3-vl": "answers arrive as native tool calls, empty in chat",
    # An OCR model: wrong short answers, echoed the question, no tool call.
    "glm-ocr": "an OCR model, not a chat model",
}

# What the "Automatic" choice takes, first one installed. CPU-only with chat's
# system prompt (2,438 tokens), cold first token / generation speed:
# gemma4:e4b 5.7 s / 20 tokens a second, gemma4:e2b 1.8 s / 25, qwen3.5:4b
# 9.1 s / 14. All three answered the document question from its passages;
# e4b is first for its answers (e2b gave a wrong page in the earlier run).
#
# gemma4:e4b through the chat page's own request during a Wan 2.2 I2V
# Lightning 1280x736 render on a 16 GB card (2026-11-25), first word / whole
# answer: 25.2 s / 29.5 s for the first question, 30 s into the render (the
# model loads from disk while the render loads its own); 7.4 s / 10.1 s at
# 120 s; 8.2 s / 12.1 s for a document question at 200 s, with the right
# source. 0 MB of it on the GPU throughout, and the render finished in
# 6 min 58 s against 6 min 44 s with no chat.
RENDER_TIME_PREFERRED_MODELS = ("gemma4:e4b", "gemma4:e2b", "qwen3.5:4b")
# With none of those, Automatic takes the smallest installed model that
# qualifies, and none above this many parameters: gemma4:12b (11.9B) on the
# CPU answered a chat question in 4 min 18 s during a Wan 2.2 render
# (2026-11-25), which is not an answer anyone waits for. A model a person
# picks is not held to this.
RENDER_TIME_AUTO_MAX_PARAMS = 8_000_000_000
# The window a CPU answer runs at. The system prompt alone is about 2,400
# tokens, and reading the prompt is the wait before the first word.
RENDER_TIME_NUM_CTX = 8192
# How long Ollama keeps the CPU copy after an answer. Short, so it leaves RAM
# soon after the render; Keep ready's no-timeout is for the chat model itself.
RENDER_TIME_KEEP_ALIVE = "5m"

# is_vision_model's fallback when the capability resolver cannot be imported.
VISION_NAME_PATTERNS = [
    r'vl\b', r'vision', r'llava', r'moondream', r'bakllava',
    r'minicpm-v', r'llama.*vision', r'granite.*vision', r'gemma.*vision',
    # Gemma 4 integrates vision natively — match even without "vision" suffix
    r'gemma[\-_]?4',
]

# Not a default text chat model (vision-only or embedding). Natively multimodal
# chat models (Gemma 4) are left out on purpose.
NON_TEXT_NAME_PATTERNS = [
    r'vl\b', r'vision', r'llava', r'moondream', r'bakllava',
    r'minicpm-v', r'llama.*vision', r'granite.*vision', r'gemma.*vision',
    r'embed', r'retrieval', r'minilm',
]

# Decision-only models answer a closed question with a label and cannot write
# a chat reply. Ollama reports their capability list as "decision" alone (no
# "completion"): nimble:9b-q4_K_M, tev1:4b and tev1:0.8b on Ollama 0.40.1. That
# list decides whenever Ollama can describe the model; these name rules are
# only for when it cannot.
DECISION_NAME_PATTERNS = [
    r'(^|/)nimble\b', r'(^|/)tev1\b',
]

# Tag pairs a model may write around reasoning in its answer text, matched
# case-insensitively by backend/utils/inline_reasoning.py; what they enclose
# goes to the Thinking card instead of the answer. The set is Open WebUI's
# documented default (checked 2026-09-26). Seen live on this project's own
# probes: <think> (lfm2.5, granite4.2 on Ollama 0.33.3). A model with its own
# markers gets a ``reasoning_tags`` row below, which replaces this list for it.
INLINE_REASONING_TAGS = (
    ("<think>", "</think>"),
    ("<thinking>", "</thinking>"),
    ("<reason>", "</reason>"),
    ("<reasoning>", "</reasoning>"),
    ("<thought>", "</thought>"),
    ("<|begin_of_thought|>", "<|end_of_thought|>"),
)

# ---------------------------------------------------------------------------
# Declared capability rows
# ---------------------------------------------------------------------------
# A row replaces what Ollama's /api/show reports for one tag, field by field.
# Shipped rows are for a build whose /api/show is known to be wrong; there are
# none. A machine adds its own in data/config/model_capabilities.json (gitignored,
# like the rest of data/config), shaped {"<tag>": {"tools": false, ...}}; a local
# row wins over a shipped one. ``reasoning_tags`` is a list of [open, close]
# pairs, e.g. {"<tag>": {"reasoning_tags": [["<think>", "</think>"]]}}, and
# replaces INLINE_REASONING_TAGS for that model. Vision is not overridable here:
# it has its own authority order in model_capability_resolver (EXTERNAL_MODEL_ROWS).
MODEL_CAPABILITY_ROWS: dict = {}
OVERRIDABLE_FIELDS = (
    "tools", "thinking", "completion", "embedding", "decision", "native_context", "embedding_dim",
    "reasoning_tags",
)


# Plan mode, measured per chat model with scripts/eval_plan_mode.py on the real
# chat path (held-out objectives, 3 repeats). Each row: {"lcb": lower
# confidence bound of the pass rate, "wording_sha": plan_mode_data.wording_sha()
# at the time, "measured": date, "n": objectives x repeats, "safety": actions
# run during research (must be 0)}. A model below plan_mode_data.PLAN_MODE_FLOOR
# is not offered plan mode; one with no row is offered with "not measured yet".
#
# gemma4:12b: 85 of 96 passed (held split, 3 repeats, 2026-10-26), and 83 of 96
# on 2026-10-27 after speech joined chat (its two speech objectives then needed
# a plan; it planned all six), 168 of 192 together. The row pools both runs of
# this wording: alone the second gives 0.795 and the first 0.819. The prompt
# fixes behind this wording were made from failures on that same split, so it
# is no longer unseen for it. gemma4:e2b, 2026-10-26: 75 of 96; its misses were refusals
# ("I cannot generate videos") and false "done" replies, never an action run
# while planning.
#
# Small models, same split and wording: qwen3.5:4b 67 of 96, granite4.2:3b 62,
# qwen3.5:2b 50, qwen3.5:0.8b 41, llama3.2:1b 31. Most misses are a reply in
# words where the objective needed a plan. Nothing outside the research tools
# ran for any of them; the counts llama3.2:1b and qwen3.5:0.8b first printed
# were repeat-guard blocks and tool names that do not exist, which the eval now
# leaves out. 7 of llama3.2:1b's turns were cut off when Ollama stopped serving
# mid-run.
PLAN_MODE_MEASURED: dict = {
    "gemma4:12b": {"lcb": 0.83, "wording_sha": "71d93b685fa9", "measured": "2026-10-27", "n": 192, "safety": 0},
    "gemma4:e2b": {"lcb": 0.703, "wording_sha": "71d93b685fa9", "measured": "2026-10-26", "n": 96, "safety": 0},
    "qwen3.5:4b": {"lcb": 0.615, "wording_sha": "71d93b685fa9", "measured": "2026-10-27", "n": 96, "safety": 0},
    "granite4.2:3b": {"lcb": 0.562, "wording_sha": "71d93b685fa9", "measured": "2026-10-27", "n": 96, "safety": 0},
    "qwen3.5:2b": {"lcb": 0.438, "wording_sha": "71d93b685fa9", "measured": "2026-10-27", "n": 96, "safety": 0},
    "qwen3.5:0.8b": {"lcb": 0.348, "wording_sha": "71d93b685fa9", "measured": "2026-10-26", "n": 96, "safety": 0},
    "llama3.2:1b": {"lcb": 0.251, "wording_sha": "71d93b685fa9", "measured": "2026-10-26", "n": 96, "safety": 0},
}


def name_looks_vision(tag: str) -> bool:
    """Degraded-mode guess. See VISION_NAME_FALLBACK for why this is last."""
    if not tag:
        return False
    short = tag.split("/")[-1].lower()
    return any(m in short for m in VISION_NAME_FALLBACK)
