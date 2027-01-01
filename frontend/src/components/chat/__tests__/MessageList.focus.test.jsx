import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { render } from "@testing-library/react";

vi.mock("../MessageItem", () => ({ default: ({ message }) => <p>{message.content}</p> }));

import MessageList from "../MessageList";

const MESSAGES = [1, 2, 3].map((n) => ({ id: String(n), message_id: n, role: "assistant", content: `reply ${n}` }));

describe("MessageList opened at one reply", () => {
  let shown;
  beforeEach(() => {
    shown = [];
    Element.prototype.getBoundingClientRect = function rect() { return { top: this.textContent === "reply 2" ? 300 : 100 }; };
    Element.prototype.scrollTo = function scrolled({ top }) { shown.push(top); };
  });

  it("scrolls to it once its chat has loaded, and says so", () => {
    const onFocused = vi.fn();
    const { rerender } = render(<MessageList messages={[]} focusMessageId={2} onFocused={onFocused} />);
    expect(onFocused).not.toHaveBeenCalled();
    rerender(<MessageList messages={MESSAGES} focusMessageId={2} onFocused={onFocused} />);
    expect(shown).toEqual([184]);
    expect(onFocused).toHaveBeenCalledTimes(1);
  });

  it("stays there when the same messages are drawn again, and follows a new one", () => {
    const follow = vi.spyOn(window, "requestAnimationFrame").mockImplementation(() => 0);
    const { rerender } = render(<MessageList messages={MESSAGES} focusMessageId={2} />);
    rerender(<MessageList messages={[...MESSAGES]} focusMessageId={null} />);
    expect(follow).not.toHaveBeenCalled();
    rerender(<MessageList messages={[...MESSAGES, { id: "4", message_id: 4, content: "reply 4" }]} focusMessageId={null} />);
    expect(follow).toHaveBeenCalledTimes(1);
    follow.mockRestore();
  });
});
