/**
 * Speaking a whole chat reply: split it into short chunks so the first words
 * play soon, synthesize the next chunk while one plays, and turn a failure
 * into one plain sentence for the person.
 */
import { translate } from "../i18n";

const SENTENCE = /[^.!?]+[.!?]+["'’”)\]]*\s*|[^.!?]+$/g;

/**
 * Split cleaned text into chunks of up to `maxSentences` sentences and about
 * `maxChars` characters. A single sentence longer than `maxChars` stays whole:
 * the engines take long sentences, and a cut mid-sentence sounds wrong.
 */
export function chunkForSpeech(text, { maxSentences = 3, maxChars = 350 } = {}) {
  const cleaned = String(text || "").trim();
  if (!cleaned) return [];
  const sentences = (cleaned.match(SENTENCE) || [cleaned]).map((s) => s.trim()).filter(Boolean);
  const chunks = [];
  let current = [];
  let length = 0;
  for (const sentence of sentences) {
    const fits = current.length < maxSentences && length + sentence.length + 1 <= maxChars;
    if (current.length && !fits) {
      chunks.push(current.join(" "));
      current = [];
      length = 0;
    }
    current.push(sentence);
    length += sentence.length + 1;
  }
  if (current.length) chunks.push(current.join(" "));
  return chunks;
}

/**
 * Play `chunks` in order. `synthesize(chunk)` resolves to something `play`
 * accepts (an audio URL) and runs for the next chunk while the current one
 * plays; `isCancelled()` is checked between steps so a stop ends the reply.
 *
 * Resolves to {spoken, total, cancelled, error}: `spoken` counts chunks that
 * finished playing, and `error` is the failure that stopped the rest, if any.
 */
export async function speakInChunks(chunks, { synthesize, play, isCancelled = () => false }) {
  const total = chunks.length;
  let next = total ? synthesize(chunks[0]) : null;
  for (let i = 0; i < total; i++) {
    let audio;
    try {
      audio = await next;
    } catch (error) {
      return { spoken: i, total, cancelled: false, error };
    }
    if (isCancelled()) return { spoken: i, total, cancelled: true, error: null };
    next = i + 1 < total ? synthesize(chunks[i + 1]) : null;
    // The prefetch is awaited on the next turn; keep a rejection from being
    // reported as unhandled meanwhile.
    if (next) next.catch(() => {});
    if (audio) {
      try {
        await play(audio);
      } catch (error) {
        return { spoken: i, total, cancelled: false, error };
      }
    }
    if (isCancelled()) return { spoken: i + 1, total, cancelled: true, error: null };
  }
  return { spoken: total, total, cancelled: false, error: null };
}

// Voice settings are a dialog opened from the Chat section of Settings.
// Audio Foundry speaks a reply only with a Kokoro voice pack installed.
// The English text; describeSpeakError words it in the interface's language.
export const NO_VOICE_INSTALLED_MESSAGE =
  "No voice is installed, so replies can't be spoken. Install one in Voice Settings (Settings → Chat → Voice chat), or start the Audio Foundry plugin with a Kokoro voice pack installed.";

/**
 * One sentence for a failed reply, naming how far it got when it got anywhere.
 * Only the backend's own `no_voice_installed` code means no voice: a 503 can
 * also be a proxy or the task queue during a restart on a machine with voices.
 */
export function describeSpeakError(error, { spoken = 0, total = 0 } = {}) {
  if (error?.data?.code === "no_voice_installed") return translate("messages.replySpeech.noVoiceInstalled");
  const reason = error?.message;
  if (spoken > 0 && total > spoken) {
    return reason
      ? translate("messages.replySpeech.stoppedPartwayReason", { reason })
      : translate("messages.replySpeech.stoppedPartway");
  }
  return reason
    ? translate("messages.replySpeech.failedReason", { reason })
    : translate("messages.replySpeech.failed");
}

// A finished sentence in streamed text: ends in . ! or ? (plus closing quotes)
// followed by whitespace. The trailing fragment is not taken until it ends.
const STREAM_SENTENCE = /[^.!?]*[.!?]+["'’”)\]]*(?=\s)/g;
// Streamed text that looks like markup, code or a tool call is not spoken
// while it streams; the whole reply is spoken when it completes.
const NOT_PROSE = /```|^\s*[[{<]|<tool|\|\s*-{3}/;

const normalize = (s) => String(s || "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");

/**
 * Speak a reply while it streams: each sentence is spoken as soon as it is
 * finished, so the first words play while the rest is still being written.
 *
 * `update(text)` takes the whole reply streamed so far; `reset()` says the
 * streamed text was withdrawn (the engine re-asked the model), which stops
 * what is playing and starts over; `finish(finalText)` takes the reply's
 * speakable text and speaks what has not been spoken yet; `cancel()` stops.
 * `prepare(sentence)` cleans one sentence for speech and returns "" to skip it.
 * `onStart`/`onEnd` bracket the time audio may be playing (the mic is gated
 * on them). `done` resolves to {spoken, cancelled, error}.
 */
export function createStreamingSpeech({ synthesize, play, isCancelled = () => false, prepare = (s) => s,
  onStart = () => {}, onEnd = () => {}, idleTimeoutMs = 30000 }) {
  let taken = 0; // sentences of the streamed text already queued
  let queued = []; // prepared sentences queued so far, in order
  let items = []; // waiting to be synthesized
  let pumping = false;
  let started = false;
  let ended = false;
  let finished = false;
  let bailed = false;
  let stopped = false;
  let spoken = 0;
  let error = null;
  let idleTimer = null;
  let resolveDone;
  const done = new Promise((resolve) => {
    resolveDone = resolve;
  });

  const cancelled = () => stopped || isCancelled();

  const end = () => {
    if (ended) return;
    ended = true;
    clearTimeout(idleTimer);
    if (started) onEnd();
    resolveDone({ spoken, cancelled: cancelled(), error });
  };

  const maybeEnd = () => {
    if ((finished && !items.length && !pumping) || (cancelled() && !pumping)) {
      end();
      return;
    }
    // Spoken up to here and the reply has gone quiet (a failed stream never
    // calls finish): stop holding the mic shut.
    clearTimeout(idleTimer);
    if (started && !pumping && !items.length) {
      idleTimer = setTimeout(() => {
        finished = true;
        maybeEnd();
      }, idleTimeoutMs);
    }
  };

  const takeNext = () => {
    const text = items.shift();
    if (text === undefined) return null;
    const p = Promise.resolve().then(() => synthesize(text));
    p.catch(() => {});
    return p;
  };

  const pump = async () => {
    if (pumping || ended) return;
    pumping = true;
    try {
      let next = takeNext();
      while (next && !cancelled()) {
        let audio = null;
        try {
          audio = await next;
        } catch (e) {
          error = e;
          stopped = true;
          break;
        }
        if (cancelled()) break;
        const following = takeNext();
        if (audio) {
          try {
            await play(audio);
            spoken += 1;
          } catch (e) {
            error = e;
            stopped = true;
            break;
          }
        }
        next = following || takeNext();
      }
    } finally {
      pumping = false;
      if (items.length && !cancelled()) pump();
      else maybeEnd();
    }
  };

  const enqueue = (sentences) => {
    const ready = sentences.map((s) => prepare(s)).filter((s) => s && s.trim());
    if (!ready.length || ended) return;
    if (!started) {
      started = true;
      onStart();
    }
    queued.push(...ready);
    items.push(...ready);
    pump();
  };

  const sentencesOf = (text) => (String(text || "").match(STREAM_SENTENCE) || []).map((s) => s.trim()).filter(Boolean);

  return {
    done,
    update(text) {
      if (finished || bailed || ended) return;
      if (NOT_PROSE.test(text || "")) {
        bailed = true;
        return;
      }
      const sentences = sentencesOf(text);
      if (sentences.length > taken) {
        const fresh = sentences.slice(taken);
        taken = sentences.length;
        enqueue(fresh);
      }
    },
    reset() {
      if (finished || ended) return;
      // What was said cannot be unsaid; what is queued is dropped.
      items = [];
      taken = 0;
    },
    finish(finalText) {
      if (finished || ended) return done;
      finished = true;
      const all = chunkForSpeech(String(finalText || ""), { maxSentences: 1, maxChars: 100000 });
      // Skip the leading sentences already queued; speak the rest.
      let k = 0;
      while (k < all.length && k < queued.length && normalize(all[k]) === normalize(queued[k])) k += 1;
      const rest = all.slice(k < queued.length ? queued.length : k);
      if (rest.length) {
        finished = false;
        enqueue(chunkForSpeech(rest.join(" ")));
        finished = true;
      }
      maybeEnd();
      return done;
    },
    cancel() {
      stopped = true;
      items = [];
      maybeEnd();
    },
  };
}
