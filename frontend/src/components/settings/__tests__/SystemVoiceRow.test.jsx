import React from "react";
import { describe, it, expect, beforeEach, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

const getSystemVoice = vi.fn();
const setSystemVoice = vi.fn();
vi.mock("../../../api/savedVoicesService", () => ({
  getSystemVoice: (...args) => getSystemVoice(...args),
  setSystemVoice: (...args) => setSystemVoice(...args),
}));

import SystemVoiceRow from "../SystemVoiceRow";

const mine = { id: "clone:my-voice.wav", name: "My voice", engine: "chatterbox", available: true };
const heart = { id: "af_heart", name: "Heart", engine: "kokoro", available: true };
const piper = { id: "libritts", name: "LibriTTS", engine: "piper-tts", available: true };
const none = { voice: "", label: "", stored: "" };

beforeEach(() => {
  getSystemVoice.mockReset();
  setSystemVoice.mockReset();
});

describe("SystemVoiceRow", () => {
  it("shows that none is set and offers the reply voice Audio Foundry speaks", async () => {
    getSystemVoice.mockResolvedValue(none);
    setSystemVoice.mockResolvedValue({ voice: mine.id, label: "My voice", stored: mine.id });
    render(<SystemVoiceRow replyVoice={mine} />);
    expect(await screen.findByText("System voice: none set")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Clear" })).toBeNull();
    expect(setSystemVoice).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Use My voice" }));
    expect(await screen.findByText("System voice: My voice")).toBeInTheDocument();
    expect(setSystemVoice).toHaveBeenCalledWith(mine.id);
    expect(screen.queryByRole("button", { name: "Use My voice" })).toBeNull();
  });

  it("clears a system voice, and offers nothing for a Piper reply voice", async () => {
    getSystemVoice.mockResolvedValue({ voice: heart.id, label: "Heart", stored: heart.id });
    setSystemVoice.mockResolvedValue(none);
    render(<SystemVoiceRow replyVoice={piper} />);
    expect(await screen.findByText("System voice: Heart")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Use / })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(await screen.findByText("System voice: none set")).toBeInTheDocument();
    expect(setSystemVoice).toHaveBeenCalledWith("");
  });

  it("does not offer the voice that already is the system voice", async () => {
    getSystemVoice.mockResolvedValue({ voice: heart.id, label: "Heart", stored: heart.id });
    render(<SystemVoiceRow replyVoice={heart} />);
    await screen.findByText("System voice: Heart");
    expect(screen.queryByRole("button", { name: /^Use / })).toBeNull();
  });

  it("shows why the system voice was not changed", async () => {
    getSystemVoice.mockResolvedValue(none);
    setSystemVoice.mockRejectedValue({ response: { data: { error: "'af_heart' is not a built-in or saved voice." } } });
    render(<SystemVoiceRow replyVoice={heart} />);
    fireEvent.click(await screen.findByRole("button", { name: "Use Heart" }));
    expect(await screen.findByText(/was not changed: 'af_heart' is not a built-in or saved voice\./)).toBeInTheDocument();
    expect(screen.getByText("System voice: none set")).toBeInTheDocument();
  });
});
