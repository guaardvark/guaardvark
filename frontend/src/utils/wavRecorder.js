// Records the microphone as a mono 16-bit WAV, for a voice reference clip.
//
// The speech-to-text recorder (voiceService) asks the browser for echo
// cancellation, noise suppression and automatic gain, which suit recognition.
// A reference clip is cloned from, so this asks for the raw capture instead:
// the processing changes how a voice sounds. WAV, because Audio Foundry reads
// it without a decoder and nothing is lost before the clone.

const TAP = "guaardvark-wav-tap";
const TAP_MODULE = `
class WavTap extends AudioWorkletProcessor {
  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (channel) this.port.postMessage(channel.slice(0));
    return true;
  }
}
registerProcessor("${TAP}", WavTap);
`;

/** Why the microphone could not be used: "unsupported" (no secure context or
 *  no microphone API), "denied", "no-microphone" or "failed". */
export const recorderErrorCode = (error) => {
  if (error?.code) return error.code;
  if (error?.name === "NotAllowedError" || error?.name === "SecurityError") return "denied";
  if (error?.name === "NotFoundError" || error?.name === "OverconstrainedError") return "no-microphone";
  return "failed";
};

export const encodeWav = (chunks, sampleRate) => {
  const frames = chunks.reduce((total, chunk) => total + chunk.length, 0);
  const buffer = new ArrayBuffer(44 + frames * 2);
  const view = new DataView(buffer);
  const text = (offset, value) => {
    for (let i = 0; i < value.length; i += 1) view.setUint8(offset + i, value.charCodeAt(i));
  };
  text(0, "RIFF");
  view.setUint32(4, 36 + frames * 2, true);
  text(8, "WAVE");
  text(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  text(36, "data");
  view.setUint32(40, frames * 2, true);
  let offset = 44;
  for (const chunk of chunks) {
    for (let i = 0; i < chunk.length; i += 1) {
      const sample = Math.max(-1, Math.min(1, chunk[i]));
      view.setInt16(offset, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true);
      offset += 2;
    }
  }
  return new Blob([buffer], { type: "audio/wav" });
};

/**
 * Start recording. `onLevel(peak)` is called with each block's peak (0..1).
 * Resolves to `{ stop, cancel }`; `stop()` resolves to
 * `{ blob, durationS, peak, sampleRate }`, `peak` being the loudest sample of
 * the whole take.
 */
export const startWavRecording = async ({ onLevel } = {}) => {
  const AudioContextClass = window.AudioContext || window.webkitAudioContext;
  if (!navigator.mediaDevices?.getUserMedia || !AudioContextClass) {
    throw Object.assign(new Error("Microphone recording is not available here."), { code: "unsupported" });
  }
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false },
  });
  const context = new AudioContextClass();
  const chunks = [];
  let frames = 0;
  let peak = 0;
  const take = (block) => {
    chunks.push(block);
    frames += block.length;
    let blockPeak = 0;
    for (let i = 0; i < block.length; i += 1) {
      const value = Math.abs(block[i]);
      if (value > blockPeak) blockPeak = value;
    }
    if (blockPeak > peak) peak = blockPeak;
    onLevel?.(blockPeak);
  };

  let moduleUrl = null;
  let tap = null;
  const release = async () => {
    try { tap?.disconnect(); } catch (_) { /* already disconnected */ }
    stream.getTracks().forEach((track) => track.stop());
    if (moduleUrl) URL.revokeObjectURL(moduleUrl);
    if (context.state !== "closed") await context.close().catch(() => {});
  };

  try {
    await context.resume();
    const source = context.createMediaStreamSource(stream);
    // The tap reaches the output through a silent gain: a node is only
    // processed while it leads to the destination, and the take must not be
    // played back into the room.
    const silent = context.createGain();
    silent.gain.value = 0;
    silent.connect(context.destination);
    if (context.audioWorklet) {
      moduleUrl = URL.createObjectURL(new Blob([TAP_MODULE], { type: "application/javascript" }));
      await context.audioWorklet.addModule(moduleUrl);
      tap = new AudioWorkletNode(context, TAP);
      tap.port.onmessage = (event) => take(event.data);
    } else {
      tap = context.createScriptProcessor(4096, 1, 1);
      tap.onaudioprocess = (event) => take(new Float32Array(event.inputBuffer.getChannelData(0)));
    }
    source.connect(tap);
    tap.connect(silent);
  } catch (error) {
    await release();
    throw error;
  }

  const sampleRate = context.sampleRate;
  return {
    stop: async () => {
      await release();
      return { blob: encodeWav(chunks, sampleRate), durationS: frames / sampleRate, peak, sampleRate };
    },
    cancel: release,
  };
};
