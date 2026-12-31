import React from "react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";

vi.mock("../../../api/varkvidService", () => ({ hearVoice: vi.fn() }));
import { hearVoice } from "../../../api/varkvidService";
import VoiceSelect from "../VoiceSelect";
import useHear from "../useHear";

const groups = [{ label: "American", voices: [{ id: "af_heart", label: "Heart" }, { id: "am_michael", label: "Michael" }] }];
const onChange = vi.fn();
const onError = vi.fn();
let players;

const Picker = () => {
  const { hear, stateOf } = useHear(onError);
  return (
    <VoiceSelect label="Voice" value="af_heart" onChange={onChange} groups={groups} piper={[]} emptyLabel="Best available" piperLabel="Piper"
      onHear={(id) => hear(id, { voice: id })} hearState={stateOf} />
  );
};
const press = (button) => act(async () => { fireEvent.click(button); });

beforeEach(() => {
  vi.clearAllMocks();
  players = [];
  vi.stubGlobal("Audio", class {
    constructor(url) { this.url = url; this.pause = vi.fn(); this.play = vi.fn(async () => {}); players.push(this); }
  });
  URL.revokeObjectURL = vi.fn();
  hearVoice.mockImplementation(async ({ voice }) => `blob:${voice}`);
});
afterEach(() => vi.unstubAllGlobals());

describe("hearing a VarkVid voice", () => {
  it("plays a voice from the open list without choosing it", async () => {
    render(<Picker />);
    fireEvent.mouseDown(screen.getByRole("combobox"));
    await press(within(screen.getByRole("listbox")).getByRole("button", { name: "Hear Michael" }));
    expect(hearVoice).toHaveBeenCalledWith({ voice: "am_michael" }, expect.anything());
    expect(players[0].play).toHaveBeenCalled();
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByRole("listbox")).toBeInTheDocument();
  });

  it("stops on a second press and replays without asking again", async () => {
    render(<Picker />);
    await press(screen.getByRole("button", { name: "Hear Heart · American" }));
    await press(screen.getByRole("button", { name: "Stop" }));
    expect(players[0].pause).toHaveBeenCalled();
    await press(screen.getByRole("button", { name: "Hear Heart · American" }));
    expect(players).toHaveLength(2);
    expect(hearVoice).toHaveBeenCalledTimes(1);
    act(() => players[1].onended());
    expect(screen.getByRole("button", { name: "Hear Heart · American" })).toBeInTheDocument();
  });

  it("says why a voice cannot be heard", async () => {
    hearVoice.mockRejectedValue(new Error("Start Audio Foundry on the Plugins page."));
    render(<Picker />);
    await press(screen.getByRole("button", { name: "Hear Heart · American" }));
    expect(onError).toHaveBeenCalledWith("Start Audio Foundry on the Plugins page.");
    expect(screen.getByRole("button", { name: "Hear Heart · American" })).toBeEnabled();
  });
});
