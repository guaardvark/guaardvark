// Voice script markup for the Voice tab: the tags plugins/audio_foundry/backends/voice_markup.py
// reads, the presets it applies, and the caret helpers the toolbar inserts them with.

// Chatterbox's emotion presets: the same values as EMOTION_PRESETS in
// plugins/audio_foundry/backends/voice_markup.py, which is what the voice is made with.
// Shown on the sliders and in the Markup guide; names and notes are in audio.json.
export const VOICE_EMOTION_PRESETS = {
  flat:      { exaggeration: 0.25, cfg_weight: 0.60, temperature: 0.50 },
  calm:      { exaggeration: 0.20, cfg_weight: 0.65, temperature: 0.45 },
  sad:       { exaggeration: 0.25, cfg_weight: 0.35, temperature: 0.55 },
  narration: { exaggeration: 0.40, cfg_weight: 0.50, temperature: 0.60 },
  neutral:   { exaggeration: 0.50, cfg_weight: 0.50, temperature: 0.80 },
  warm:      { exaggeration: 0.60, cfg_weight: 0.45, temperature: 0.80 },
  happy:     { exaggeration: 0.85, cfg_weight: 0.45, temperature: 0.90 },
  emphatic:  { exaggeration: 0.75, cfg_weight: 0.40, temperature: 0.90 },
  dramatic:  { exaggeration: 1.00, cfg_weight: 0.30, temperature: 1.00 },
  angry:     { exaggeration: 1.25, cfg_weight: 0.35, temperature: 0.90 },
  yell:      { exaggeration: 1.45, cfg_weight: 0.30, temperature: 0.95 },
};

// Other names a script may use for a preset (EMOTION_ALIASES there).
export const VOICE_EMOTION_ALIASES = {
  calm: ["soft", "whisper"],
  sad: ["somber"],
  happy: ["excited"],
  yell: ["shout", "scream"],
};

export const DEFAULT_VOICE_EMOTION = "neutral";

export const VOICE_EMOTION_ORDER = [
  "neutral",
  "narration",
  "warm",
  "calm",
  "flat",
  "sad",
  "happy",
  "emphatic",
  "dramatic",
  "angry",
  "yell",
];

export const TOOLBAR_EMOTION_CHIPS = [
  "calm",
  "warm",
  "sad",
  "happy",
  "emphatic",
  "dramatic",
  "angry",
  "yell",
];

export const PAUSE_PRESETS = ["0.5s", "1s", "2s"];

export const TURBO_REACTION_TAGS = [
  "laugh",
  "chuckle",
  "sigh",
  "gasp",
  "cough",
  "sniff",
  "clear throat",
  "groan",
  "shush",
];

export const EXAMPLE_VOICE_SCRIPT = `[narration]Welcome back. Before we dive in, take a breath.[/narration]

[calm]Notice how quiet the room gets when everything slows down.[/calm] [pause 1.2s]

[angry]Wait a second — did anyone actually check the sensors before launching?![/angry]

[yell]Shut the valve down right now![/yell] [pause 0.8s]

[sad]We barely made it out in time...[/sad] [sigh]`;

const RECOGNIZED_EMOTION_WORDS = new Set([
  ...Object.keys(VOICE_EMOTION_PRESETS),
  ...Object.values(VOICE_EMOTION_ALIASES).flat(),
  "whispering",
  "yelling",
]);

const REACTION_SET = new Set(TURBO_REACTION_TAGS);

const PAUSE_INNER_RE = /^(?:pause|break)\s*:?\s*(\d+(?:\.\d+)?)\s*(ms|s)?$/i;
const TONE_INNER_RE = /^(?:tone|emotion)\s*:?\s*([a-z_ -]+)$/i;
const NUM_OPEN_RE = /^(?:intensity|exaggeration|pace|cfg|cfg_weight|temp|temperature)\s*:?\s*-?\d+(?:\.\d+)?$/i;
const NUM_CLOSE_RE = /^\/\s*(?:intensity|exaggeration|pace|cfg|cfg_weight|temp|temperature)$/i;

const isRecognizedInner = (raw) => {
  const inner = String(raw || "").trim().replace(/\s+/g, " ").toLowerCase();
  if (!inner) return false;
  if (PAUSE_INNER_RE.test(inner)) return true;
  if (REACTION_SET.has(inner)) return true;
  if (inner === "reset") return true;
  const toneMatch = inner.match(TONE_INNER_RE);
  if (toneMatch) {
    const t = toneMatch[1].trim();
    return t === "reset" || t === "default" || RECOGNIZED_EMOTION_WORDS.has(t);
  }
  if (inner.startsWith("/")) {
    const closeName = inner.slice(1).trim();
    return RECOGNIZED_EMOTION_WORDS.has(closeName) || NUM_CLOSE_RE.test(inner);
  }
  return RECOGNIZED_EMOTION_WORDS.has(inner) || NUM_OPEN_RE.test(inner);
};

/**
 * Estimate spoken characters, estimated Chatterbox chunks (~220 chars each),
 * total pause seconds, and whether Turbo reaction tags appear in `text`.
 */
export const inspectVoiceScript = (text) => {
  const src = String(text || "");
  let spoken = "";
  let pauseSeconds = 0;
  const reactions = [];

  const tokenRe = /\\\[([^[\]\n]+)\]|\[([^[\]\n]+)\]|(\r?\n[ \t]*\r?\n+)/g;
  let pos = 0;
  let match;
  let lastWasPause = false;
  while ((match = tokenRe.exec(src)) !== null) {
    if (match.index > pos) {
      const slice = src.slice(pos, match.index);
      if (slice.trim()) lastWasPause = false;
      spoken += slice;
    }
    pos = tokenRe.lastIndex;

    if (match[1] !== undefined) {
      spoken += `[${match[1]}]`;
      lastWasPause = false;
      continue;
    }
    if (match[3] !== undefined) {
      if (!lastWasPause && spoken.trim().length > 0) {
        pauseSeconds += 0.45;
        lastWasPause = true;
      }
      continue;
    }
    const inner = String(match[2] || "").trim().replace(/\s+/g, " ");
    const low = inner.toLowerCase();
    if (!isRecognizedInner(inner)) {
      spoken += match[0];
      lastWasPause = false;
      continue;
    }
    const pMatch = low.match(PAUSE_INNER_RE);
    if (pMatch) {
      const amt = Number(pMatch[1]);
      const secs = (pMatch[2] || "s").toLowerCase() === "ms" ? amt / 1000 : amt;
      pauseSeconds += Math.max(0.05, Math.min(30, secs));
      lastWasPause = true;
    } else if (REACTION_SET.has(low)) {
      reactions.push(low);
    }
  }
  if (pos < src.length) spoken += src.slice(pos);

  const spokenChars = spoken.replace(/\s+/g, " ").trim().length;
  const estimatedChunks = spokenChars > 0 ? Math.max(1, Math.ceil(spokenChars / 220)) : 0;
  return {
    spokenChars,
    estimatedChunks,
    pauseSeconds: Math.round(pauseSeconds * 100) / 100,
    reactions: Array.from(new Set(reactions)),
  };
};

/**
 * Insert a self-closing tag (e.g. `[pause 1s]` or `[laugh]`) at `selStart..selEnd`.
 */
export const insertPointTag = (text, selStart, selEnd, tag) => {
  const src = String(text || "");
  const start = selStart == null ? src.length : Math.max(0, Math.min(selStart, src.length));
  const end = selEnd == null ? start : Math.max(start, Math.min(selEnd, src.length));
  const before = src.slice(0, start);
  const after = src.slice(end);
  const lead = before && !/[\s\n]$/.test(before) ? " " : "";
  const trail = after && !/^[\s\n.,!?;:]/.test(after) ? " " : "";
  const next = `${before}${lead}${tag}${trail}${after}`;
  const caret = before.length + lead.length + tag.length + trail.length;
  return { text: next, selectionStart: caret, selectionEnd: caret };
};

/**
 * Wrap the selected span in `[tag]...[/tag]`, or insert `[tag][/tag]` with caret inside.
 */
export const wrapSelectionWithTag = (text, selStart, selEnd, tagName) => {
  const src = String(text || "");
  const start = selStart == null ? src.length : Math.max(0, Math.min(selStart, src.length));
  const end = selEnd == null ? start : Math.max(start, Math.min(selEnd, src.length));
  const selected = src.slice(start, end);
  const open = `[${tagName}]`;
  const close = `[/${tagName}]`;
  const next = `${src.slice(0, start)}${open}${selected}${close}${src.slice(end)}`;
  if (selected.length > 0) {
    const caret = start + open.length + selected.length + close.length;
    return { text: next, selectionStart: caret, selectionEnd: caret };
  }
  const inside = start + open.length;
  return { text: next, selectionStart: inside, selectionEnd: inside };
};
