import React from "react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import axios from "axios";
import ChatTurnRecovery, { chatRecoveryOf } from "../ChatTurnRecovery";
import { POLL_MS, resetModelDownloads } from "../../../stores/useModelDownloadsStore";

// Only the network is replaced: the pull routes (axios) and the plugin start
// (fetch). The notice and the real downloads store run.
vi.mock("axios");

const PULL = "/api/ollama-models/pull";
const PULL_STATUS = "/api/ollama-models/pull-status";
const MODEL = "gemma4:e4b";

let statuses;
let pullAnswer;
let startAnswer;
const starts = [];

const tick = async (n = 1) => {
  for (let i = 0; i < n; i += 1) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(POLL_MS);
    });
  }
};

beforeEach(() => {
  vi.useFakeTimers();
  resetModelDownloads();
  sessionStorage.clear();
  starts.length = 0;
  statuses = [{ is_downloading: false, status: "idle" }];
  pullAnswer = async () => ({ data: { success: true, data: { model: MODEL, status: {} } } });
  startAnswer = { success: true, error: null };
  axios.get.mockReset();
  axios.post.mockReset();
  axios.get.mockImplementation(async (url) => {
    if (url !== PULL_STATUS) throw new Error(`no answer for ${url}`);
    const data = statuses.length > 1 ? statuses.shift() : statuses[0];
    return { data: { success: true, data } };
  });
  axios.post.mockImplementation((url, body) => {
    if (url !== PULL) throw new Error(`no answer for ${url}`);
    return pullAnswer(body);
  });
  global.fetch = vi.fn(async (url, options = {}) => {
    starts.push({ url: String(url), body: options.body ? JSON.parse(options.body) : null });
    return {
      ok: true, status: 200, headers: { get: () => "application/json" },
      json: async () => startAnswer, text: async () => JSON.stringify(startAnswer),
    };
  });
});

afterEach(() => {
  vi.useRealTimers();
});

const show = (payload) => {
  const onResend = vi.fn();
  const onDismiss = vi.fn();
  render(<ChatTurnRecovery recovery={chatRecoveryOf(payload)} onResend={onResend} onDismiss={onDismiss} />);
  return { onResend, onDismiss };
};
const missing = { code: "model_missing", model: MODEL, error: `The model ${MODEL} is not installed in Ollama yet` };
const down = { code: "ollama_down", reason: "", external: false, error: "Ollama is not running" };

describe("chatRecoveryOf", () => {
  it("offers a recovery only for the two codes", () => {
    expect(chatRecoveryOf({ error: "LLM error: boom" })).toBeNull();
    expect(chatRecoveryOf({ code: "model_missing" })).toBeNull();
    expect(chatRecoveryOf(missing)).toMatchObject({ code: "model_missing", model: MODEL });
    expect(chatRecoveryOf({ ...down, external: true })).toMatchObject({ code: "ollama_down", external: true });
  });
});

describe("a picture with no model that reads pictures", () => {
  const blind = { code: "vision_model_missing", model: MODEL, error: "No installed model can read pictures" };

  it("installs the model and then sends the message again", async () => {
    pullAnswer = async () => ({ data: { success: true, data: { model: MODEL, already_installed: true } } });
    expect(chatRecoveryOf({ code: "vision_model_missing" })).toBeNull();
    const { onResend } = show(blind);
    expect(screen.getByText(/No installed model can read pictures/)).toBeInTheDocument();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: `Install ${MODEL}` }));
    });
    expect(axios.post).toHaveBeenCalledWith(PULL, { model: MODEL });
    expect(onResend).toHaveBeenCalledTimes(1);
  });
});

describe("a screen task without the agent display's packages", () => {
  const need = {
    code: "display_packages_missing", error: "needs xvfb", missing_apt_packages: ["xvfb", "x11vnc"],
    missing_pip_packages: ["mss"], install_method: "pkexec", can_auto_install: true, manual_command: null,
  };

  it("installs them and then sends the message again", async () => {
    startAnswer = { success: true };
    const { onResend } = show(need);
    expect(screen.getByText(/xvfb, x11vnc, mss/)).toBeInTheDocument();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Install and start" }));
    });
    expect(starts.map((s) => s.url)).toEqual(["/api/agent-control/install-display"]);
    expect(onResend).toHaveBeenCalledTimes(1);
  });

  it("shows the command to run when the machine cannot be asked for its password", async () => {
    const command = "sudo apt-get update && sudo apt-get install -y xvfb";
    const { onResend } = show({ ...need, install_method: "none", can_auto_install: false, manual_command: command });
    expect(screen.getByText(command)).toBeInTheDocument();
    expect(starts).toEqual([]);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    });
    expect(onResend).toHaveBeenCalledTimes(1);
  });
});

describe("a missing chat model", () => {
  it("installs it with progress and then sends the message again", async () => {
    statuses = [
      { is_downloading: true, current_model: MODEL, status: "downloading", progress: 40 },
      { is_downloading: false, current_model: MODEL, status: "completed", progress: 100 },
    ];
    const { onResend } = show(missing);
    expect(screen.getByText(/gemma4:e4b is not installed yet/)).toBeInTheDocument();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: `Install ${MODEL}` }));
    });
    expect(axios.post).toHaveBeenCalledWith(PULL, { model: MODEL });
    expect(screen.getByText(/Installing gemma4:e4b/)).toBeInTheDocument();
    expect(onResend).not.toHaveBeenCalled();
    await tick();
    expect(screen.getByText("40%")).toBeInTheDocument();
    expect(onResend).not.toHaveBeenCalled();
    await tick();
    expect(onResend).toHaveBeenCalledTimes(1);
  });

  it("sends again at once when the model turns out to be installed", async () => {
    pullAnswer = async () => ({ data: { success: true, data: { model: MODEL, already_installed: true } } });
    const { onResend } = show(missing);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: `Install ${MODEL}` }));
    });
    expect(onResend).toHaveBeenCalledTimes(1);
  });

  it("shows why a pull failed and keeps Install", async () => {
    statuses = [
      { is_downloading: true, current_model: MODEL, status: "downloading", progress: 5 },
      { is_downloading: false, current_model: MODEL, status: "failed", error: "pull model manifest: file does not exist" },
    ];
    const { onResend } = show(missing);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: `Install ${MODEL}` }));
    });
    await tick(2);
    expect(screen.getByText(/was not installed: pull model manifest/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: `Install ${MODEL}` })).toBeEnabled();
    expect(onResend).not.toHaveBeenCalled();
  });

  it("shows why a pull could not start", async () => {
    pullAnswer = async () => {
      const err = new Error("Request failed");
      err.response = { status: 503, data: { success: false, error: { message: "Ollama is not running.", code: "OLLAMA_OFFLINE" } } };
      throw err;
    };
    const { onResend } = show(missing);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: `Install ${MODEL}` }));
    });
    expect(screen.getByText(/was not installed: Ollama is not running\./)).toBeInTheDocument();
    expect(onResend).not.toHaveBeenCalled();
  });
});

describe("a stopped Ollama", () => {
  it("starts it through the chat route and then sends the message again", async () => {
    const { onResend } = show(down);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Start Ollama" }));
    });
    expect(starts).toHaveLength(1);
    expect(starts[0].url).toMatch(/\/gpu\/memory\/intent$/);
    expect(starts[0].body).toEqual({ route: "/chat", user_start: true });
    expect(onResend).toHaveBeenCalledTimes(1);
  });

  it("shows the reason the turn's own start gave", () => {
    show({ ...down, reason: "automatic start failed: plugin 'ollama' is user-disabled" });
    expect(screen.getByText(/Ollama did not start: automatic start failed: plugin 'ollama' is user-disabled/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start Ollama" })).toBeEnabled();
  });

  it("shows why Start failed and keeps the button", async () => {
    startAnswer = { success: false, error: "could not start 'ollama': Start script failed" };
    const { onResend } = show(down);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Start Ollama" }));
    });
    expect(screen.getByText(/Ollama did not start: could not start 'ollama'/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start Ollama" })).toBeEnabled();
    expect(onResend).not.toHaveBeenCalled();
  });

  it("offers only Send again for an Ollama the person runs", () => {
    const { onResend } = show({ ...down, external: true, error: "Ollama is not running. Start your Ollama." });
    expect(screen.queryByRole("button", { name: "Start Ollama" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Send again" }));
    expect(onResend).toHaveBeenCalledTimes(1);
    expect(starts).toHaveLength(0);
  });
});
