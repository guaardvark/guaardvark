import React from "react";
import { describe, it, expect, beforeEach, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

const getOutsideAgents = vi.fn();
const setOutsideAgents = vi.fn();
vi.mock("../../../api/settingsService", () => ({
  getOutsideAgents: (...args) => getOutsideAgents(...args),
  setOutsideAgents: (...args) => setOutsideAgents(...args),
}));

import OutsideAgentsSetting from "../OutsideAgentsSetting";

const OFF = { chat: false, self_improvement: false, agent_tasks: false };
const chip = (name) => screen.getByRole("switch", { name });

beforeEach(() => {
  getOutsideAgents.mockReset();
  setOutsideAgents.mockReset();
});

describe("OutsideAgentsSetting", () => {
  it("shows three switches, all off as the backend reports them", async () => {
    getOutsideAgents.mockResolvedValue({ data: { switches: OFF } });
    render(<OutsideAgentsSetting />);
    await waitFor(() => expect(chip("Chat with Guaardvark")).not.toBeDisabled());
    for (const name of ["Chat with Guaardvark", "Start self-improvement fixes", "Run agent screen tasks"]) {
      expect(chip(name)).toHaveAttribute("aria-checked", "false");
    }
    expect(setOutsideAgents).not.toHaveBeenCalled();
  });

  it("turns one switch on and leaves the others", async () => {
    getOutsideAgents.mockResolvedValue({ data: { switches: OFF } });
    setOutsideAgents.mockResolvedValue({ data: { switches: { ...OFF, chat: true } } });
    const showMessage = vi.fn();
    render(<OutsideAgentsSetting showMessage={showMessage} />);
    await waitFor(() => expect(chip("Chat with Guaardvark")).not.toBeDisabled());
    fireEvent.click(chip("Chat with Guaardvark"));
    await waitFor(() => expect(chip("Chat with Guaardvark")).toHaveAttribute("aria-checked", "true"));
    expect(setOutsideAgents).toHaveBeenCalledWith({ chat: true });
    expect(chip("Run agent screen tasks")).toHaveAttribute("aria-checked", "false");
    expect(showMessage).toHaveBeenCalledWith("Turned on. Agents see it the next time they connect.", "success");
  });

  it("stays off and says so when the backend refuses", async () => {
    getOutsideAgents.mockResolvedValue({ data: { switches: OFF } });
    setOutsideAgents.mockResolvedValue({ error: "mcp.json could not be read" });
    const showMessage = vi.fn();
    render(<OutsideAgentsSetting showMessage={showMessage} />);
    await waitFor(() => expect(chip("Run agent screen tasks")).not.toBeDisabled());
    fireEvent.click(chip("Run agent screen tasks"));
    await waitFor(() => expect(showMessage).toHaveBeenCalledWith("mcp.json could not be read", "error"));
    expect(chip("Run agent screen tasks")).toHaveAttribute("aria-checked", "false");
  });
});
