import { describe, expect, it } from "vitest";
import { encodeWav, recorderErrorCode } from "./wavRecorder";

const header = async (blob) => new DataView(await blob.arrayBuffer());
const tag = (view, at) => String.fromCharCode(...[0, 1, 2, 3].map((i) => view.getUint8(at + i)));

describe("encodeWav", () => {
  it("writes a mono 16-bit PCM header for the context's sample rate", async () => {
    const blob = encodeWav([new Float32Array(100), new Float32Array(60)], 48000);
    const view = await header(blob);
    expect(blob.type).toBe("audio/wav");
    expect(tag(view, 0)).toBe("RIFF");
    expect(tag(view, 8)).toBe("WAVE");
    expect(view.getUint16(20, true)).toBe(1);
    expect(view.getUint16(22, true)).toBe(1);
    expect(view.getUint32(24, true)).toBe(48000);
    expect(view.getUint16(34, true)).toBe(16);
    expect(view.getUint32(40, true)).toBe(320);
    expect(view.byteLength).toBe(44 + 320);
  });

  it("keeps the samples in order and clamps what is out of range", async () => {
    const view = await header(encodeWav([new Float32Array([0, 0.5]), new Float32Array([-2, 2])], 24000));
    expect(view.getInt16(44, true)).toBe(0);
    expect(view.getInt16(46, true)).toBe(Math.trunc(0.5 * 0x7fff));
    expect(view.getInt16(48, true)).toBe(-0x8000);
    expect(view.getInt16(50, true)).toBe(0x7fff);
  });
});

describe("recorderErrorCode", () => {
  it("names why the microphone could not be used", () => {
    expect(recorderErrorCode({ code: "unsupported" })).toBe("unsupported");
    expect(recorderErrorCode({ name: "NotAllowedError" })).toBe("denied");
    expect(recorderErrorCode({ name: "NotFoundError" })).toBe("no-microphone");
    expect(recorderErrorCode(new Error("boom"))).toBe("failed");
  });
});
