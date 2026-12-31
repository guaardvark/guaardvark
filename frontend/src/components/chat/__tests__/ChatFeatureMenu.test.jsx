import React from "react";
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";

import ChatFeatureMenu from "../ChatFeatureMenu";

const openGrid = (props) => {
  render(<ChatFeatureMenu {...props} />);
  fireEvent.click(screen.getByTestId("chat-features-open"));
};

beforeEach(() => vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({ ok: false }))));
afterEach(() => vi.unstubAllGlobals());

describe("ChatFeatureMenu lesson tile", () => {
  it("starts a lesson", () => {
    const onMode = vi.fn();
    openGrid({ onMode, modes: { plan: false, agent: false, lesson: false } });
    const tile = screen.getByTestId("chat-feature-lesson");
    expect(tile).toHaveTextContent("Lesson");
    fireEvent.click(tile);
    expect(onMode).toHaveBeenCalledWith("lesson");
  });

  it("offers to end the lesson in progress", () => {
    openGrid({ modes: { plan: false, agent: false, lesson: true } });
    const tile = screen.getByTestId("chat-feature-lesson");
    expect(tile).toHaveTextContent("End lesson");
    expect(tile).toHaveAttribute("aria-pressed", "true");
  });

  it("is left out where the chat has no lessons", () => {
    openGrid({ modes: { plan: false, agent: false } });
    expect(screen.queryByTestId("chat-feature-lesson")).not.toBeInTheDocument();
    expect(screen.getByTestId("chat-feature-plan")).toBeInTheDocument();
  });
});
