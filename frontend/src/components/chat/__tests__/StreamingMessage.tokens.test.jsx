import React, { createRef } from "react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, act } from "@testing-library/react";
import StreamingMessage from "../StreamingMessage";

// A chat service whose events the test fires by hand.
function fakeChatService() {
  const handlers = {};
  const on = (name) => (cb) => { handlers[name] = cb; };
  return {
    handlers,
    onToken: on("token"),
    onComplete: on("complete"),
    onError: on("error"),
    onThinking: on("thinking"),
    onReasoning: on("reasoning"),
    onToolCall: on("toolCall"),
    onToolResult: on("toolResult"),
    onToolOutputChunk: on("toolOutputChunk"),
    onToolApprovalRequest: on("toolApprovalRequest"),
    onPlanStepDone: on("planStepDone"),
    onImage: on("image"),
    onVideo: on("video"),
    onAudio: on("audio"),
    sendToolApproval: vi.fn(),
    cleanup: vi.fn(),
  };
}

describe("StreamingMessage token rendering", () => {
  let frames;
  beforeEach(() => {
    frames = [];
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      frames.push(cb);
      return frames.length;
    });
    vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});
  });
  afterEach(() => vi.restoreAllMocks());

  const runFrames = () => act(() => {
    const pending = frames;
    frames = [];
    pending.forEach((cb) => cb(performance.now()));
  });

  it("applies the tokens of one frame together, in order", () => {
    const svc = fakeChatService();
    render(<StreamingMessage chatService={svc} sessionId="s1" />);
    act(() => {
      svc.handlers.token({ session_id: "s1", content: "Hello" });
      svc.handlers.token({ session_id: "s1", content: ", " });
      svc.handlers.token({ session_id: "s1", content: "world" });
    });
    // One frame was asked for, not three.
    expect(frames).toHaveLength(1);
    expect(screen.queryByText("Hello, world")).toBeNull();
    runFrames();
    expect(screen.getByText("Hello, world")).toBeTruthy();
  });

  it("a reset drops what was held before it", () => {
    const svc = fakeChatService();
    render(<StreamingMessage chatService={svc} sessionId="s1" />);
    act(() => {
      svc.handlers.token({ session_id: "s1", content: "thinking out loud" });
      svc.handlers.token({ session_id: "s1", content: "", reset: true });
      svc.handlers.token({ session_id: "s1", content: "The answer." });
    });
    runFrames();
    expect(screen.getByText("The answer.")).toBeTruthy();
    expect(screen.queryByText(/thinking out loud/)).toBeNull();
  });

  it("the partial state a stop reads includes tokens not yet drawn", () => {
    const svc = fakeChatService();
    const ref = createRef();
    render(<StreamingMessage ref={ref} chatService={svc} sessionId="s1" />);
    act(() => {
      svc.handlers.token({ session_id: "s1", content: "Half" });
    });
    runFrames();
    act(() => {
      svc.handlers.token({ session_id: "s1", content: " a reply" });
    });
    expect(ref.current.getPartialState().content).toBe("Half a reply");
  });

  it("the final response replaces held tokens instead of being appended to", () => {
    const svc = fakeChatService();
    const onComplete = vi.fn();
    render(<StreamingMessage chatService={svc} sessionId="s1" onComplete={onComplete} />);
    act(() => {
      svc.handlers.token({ session_id: "s1", content: "Final ans" });
      svc.handlers.complete({ session_id: "s1", response: "Final answer." });
    });
    runFrames();
    expect(onComplete).toHaveBeenCalled();
    expect(screen.queryByText("Final answer.Final ans")).toBeNull();
  });
});
