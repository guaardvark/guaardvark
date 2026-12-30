import React from "react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";

vi.mock("axios", () => ({ default: { get: vi.fn(), post: vi.fn() } }));
vi.mock("../../api/sharedSocket", () => ({
  openSocket: () => ({ on: () => {}, emit: () => {}, disconnect: () => {} }),
}));
vi.mock("../../hooks/useGpuIntent", () => ({ startPluginsForRoute: vi.fn() }));
vi.mock("../../components/layout/PageLayout", () => ({ default: ({ children }) => <div>{children}</div> }));
vi.mock("../../components/layout/PageStatus", () => ({
  default: () => null,
  PagePrimaryAction: ({ children }) => <div>{children}</div>,
  StatusChip: () => null,
}));
vi.mock("../../components/board", () => ({
  CardWorkspace: ({ cards }) => <div>{cards.map((card) => <section key={card.id}>{card.body}</section>)}</div>,
}));
vi.mock("../../components/audio/AudioTracks", () => ({
  default: ({ refreshKey }) => <div data-testid="tracks">{`tracks read ${refreshKey}`}</div>,
}));
vi.mock("../../components/audio/MyVoices", () => ({ default: () => null }));
vi.mock("../../components/audio/SingInMyVoice", () => ({ default: () => null }));
vi.mock("../../components/audio/CoverMyRecording", () => ({ default: () => null }));
vi.mock("../../components/audio/VoiceClipManager", () => ({ default: () => null }));
vi.mock("../../components/audio/WaveformPlayer", () => ({ default: () => null }));
vi.mock("../../components/jobs/ScheduleRequestButton", () => ({ default: () => null }));

import axios from "axios";
import AudioFoundryPage from "../AudioFoundryPage";

let jobList;

const job = (over) => ({
  id: "job-music",
  intent: "music",
  status: "running",
  progress: { current: 3, total: 10, stage: "" },
  params: {},
  result: null,
  ...over,
});

const renderPage = async () => {
  render(<MemoryRouter><AudioFoundryPage /></MemoryRouter>);
  await act(async () => {});
};

const nextPoll = () => act(async () => { await vi.advanceTimersByTimeAsync(5000); });

describe("Audio Studio: jobs started elsewhere", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    window.localStorage.clear();
    jobList = { jobs: [], inline_active: 0 };
    axios.get.mockImplementation(async (url) => {
      if (url.endsWith("/audio-foundry/jobs")) return { data: jobList };
      return { data: {} };
    });
    axios.post.mockResolvedValue({ data: {} });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("shows a running song with its progress", async () => {
    jobList = { jobs: [job()], inline_active: 0 };
    await renderPage();

    const line = await screen.findByTestId("other-audio-job");
    expect(within(line).getByText("A song is being made.")).toBeInTheDocument();
    expect(within(line).getByText("3 of 10 (30%)")).toBeInTheDocument();
    expect(within(line).getByRole("progressbar")).toHaveAttribute("aria-valuenow", "30");
  });

  it("names a voice clip and a sound effect, and says a queued job is waiting", async () => {
    jobList = {
      jobs: [
        job({ id: "job-voice", intent: "voice", status: "queued", progress: { current: 0, total: 0 } }),
        job({ id: "job-fx", intent: "fx", progress: { current: 0, total: 0 } }),
      ],
      inline_active: 0,
    };
    await renderPage();

    const lines = await screen.findAllByTestId("other-audio-job");
    expect(lines).toHaveLength(2);
    expect(within(lines[0]).getByText("A voice clip is being made.")).toBeInTheDocument();
    expect(within(lines[0]).getByText("Queued… waiting for the GPU.")).toBeInTheDocument();
    expect(within(lines[1]).getByText("A sound effect is being made.")).toBeInTheDocument();
    expect(within(lines[1]).getByText("Generating high-fidelity audio on local GPU.")).toBeInTheDocument();
  });

  it("does not show finished, failed or cancelled jobs", async () => {
    jobList = {
      jobs: [
        job({ id: "a", status: "done" }),
        job({ id: "b", status: "error" }),
        job({ id: "c", status: "cancelled" }),
      ],
      inline_active: 0,
    };
    await renderPage();
    await nextPoll();

    expect(screen.queryByTestId("other-audio-job")).not.toBeInTheDocument();
  });

  it("shows nothing and no error while Audio Foundry cannot be reached", async () => {
    jobList = { jobs: [job()], inline_active: 0 };
    await renderPage();
    expect(await screen.findByTestId("other-audio-job")).toBeInTheDocument();
    const alertsBefore = screen.queryAllByRole("alert").length;

    axios.get.mockImplementation(async (url) => {
      if (url.endsWith("/audio-foundry/jobs")) throw Object.assign(new Error("503"), { response: { status: 503 } });
      return { data: {} };
    });
    await nextPoll();

    expect(screen.queryByTestId("other-audio-job")).not.toBeInTheDocument();
    expect(screen.queryAllByRole("alert")).toHaveLength(alertsBefore);
  });

  it("cancels the job through its cancel route", async () => {
    jobList = { jobs: [job()], inline_active: 0 };
    await renderPage();
    const line = await screen.findByTestId("other-audio-job");

    await act(async () => fireEvent.click(within(line).getByRole("button", { name: "Cancel" })));

    expect(axios.post).toHaveBeenCalledWith("/api/audio-foundry/jobs/job-music/cancel");
    expect(within(line).getByRole("button", { name: "Cancel" })).toBeDisabled();
  });

  it("reads the Tracks card again when the job finishes", async () => {
    jobList = { jobs: [job()], inline_active: 0 };
    await renderPage();
    await screen.findByTestId("other-audio-job");
    expect(screen.getByTestId("tracks")).toHaveTextContent("tracks read 0");

    jobList = { jobs: [job({ status: "done", progress: { current: 10, total: 10 } })], inline_active: 0 };
    await nextPoll();

    expect(screen.queryByTestId("other-audio-job")).not.toBeInTheDocument();
    expect(screen.getByTestId("tracks")).toHaveTextContent("tracks read 1");
  });

  it("does not read the Tracks card again when the job is cancelled", async () => {
    jobList = { jobs: [job()], inline_active: 0 };
    await renderPage();
    await screen.findByTestId("other-audio-job");

    jobList = { jobs: [job({ status: "cancelled" })], inline_active: 0 };
    await nextPoll();

    expect(screen.queryByTestId("other-audio-job")).not.toBeInTheDocument();
    expect(screen.getByTestId("tracks")).toHaveTextContent("tracks read 0");
  });

  it("does not show the page's own job a second time", async () => {
    window.localStorage.setItem("guaardvark.savedSettings.audioFoundryDrafts", JSON.stringify({ voiceText: "Hello there" }));
    axios.get.mockImplementation(async (url) => {
      if (url.endsWith("/audio-foundry/jobs")) return { data: jobList };
      if (url.endsWith("/audio-foundry/models")) return { data: { success: true, models: [], plugin: { running: true } } };
      if (url.endsWith("/audio-foundry/jobs/job-own")) return { data: { id: "job-own", status: "running", progress: { current: 1, total: 4 } } };
      return { data: {} };
    });
    axios.post.mockImplementation(async (url) => (
      url.endsWith("/generate/voice") ? { status: 202, data: { job_id: "job-own" } } : { data: {} }
    ));
    await renderPage();

    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Generate Voiceover" })));
    jobList = {
      jobs: [job({ id: "job-own", intent: "voice" }), job({ id: "job-chat", intent: "fx" })],
      inline_active: 0,
    };
    await nextPoll();

    const lines = screen.getAllByTestId("other-audio-job");
    expect(lines).toHaveLength(1);
    expect(within(lines[0]).getByText("A sound effect is being made.")).toBeInTheDocument();
  });

  it("stops reading the list while the page is hidden", async () => {
    await renderPage();
    const reads = () => axios.get.mock.calls.filter(([url]) => url.endsWith("/audio-foundry/jobs")).length;
    expect(reads()).toBe(1);

    const visibility = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    await nextPoll();
    expect(reads()).toBe(1);

    visibility.mockReturnValue("visible");
    await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
    expect(reads()).toBe(2);
    visibility.mockRestore();
  });
});
