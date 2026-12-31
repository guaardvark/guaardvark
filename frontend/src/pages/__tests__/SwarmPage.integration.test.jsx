import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { LayoutProvider } from "../../contexts/LayoutContext";
import SwarmPage from "../SwarmPage";

// Only the network is replaced: the page and the real swarmService run.
const launches = [];
const starts = [];
let connectivity;
// The swarm service and its plugin: whether it answers, the plugin's status
// on the Plugins page, and why a start fails (null: it starts).
let service;

const answer = (data) => ({
  ok: true, status: 200, headers: { get: () => "application/json" },
  json: async () => ({ success: true, data }), text: async () => JSON.stringify({ success: true, data }),
});

vi.mock("../../api/sharedSocket", () => ({
  openSocket: () => ({ on() {}, off() {}, emit() {}, disconnect() {} }),
}));
vi.mock("../../components/common/SnackbarProvider", () => ({
  useSnackbar: () => ({ showMessage: () => {} }),
}));

beforeEach(() => {
  launches.length = 0;
  starts.length = 0;
  service = { online: true, pluginStatus: "running", startError: null };
  connectivity = {
    online: false, flight_mode: false, integration: "merge", remove_failed_branches: false,
    backends: [{ name: "guaardvark", available: true, installed: true, requires_internet: false, priority: 1 }],
  };
  global.fetch = vi.fn(async (url, options = {}) => {
    if (String(url).endsWith("/swarm/launch")) {
      launches.push(JSON.parse(options.body));
      return answer({ swarm_id: "swarm-1" });
    }
    if (String(url).includes("/swarm/connectivity")) return answer(connectivity);
    if (String(url).endsWith("/plugins/swarm")) return answer({ id: "swarm", status: service.pluginStatus });
    if (String(url).endsWith("/gpu/memory/intent")) {
      const body = JSON.parse(options.body);
      if (!body.user_start) return answer({});
      starts.push(body);
      if (!service.startError) Object.assign(service, { online: true, pluginStatus: "running" });
      const reply = { success: !service.startError, error: service.startError };
      return { ...answer(reply), json: async () => reply, text: async () => JSON.stringify(reply) };
    }
    return answer({ swarms: [], templates: [], count: 0, service_online: service.online, status: "healthy" });
  });
});

const openLaunch = async () => {
  render(<MemoryRouter><LayoutProvider><SwarmPage /></LayoutProvider></MemoryRouter>);
  fireEvent.click((await screen.findAllByRole("button", { name: "Launch Swarm" }))[0]);
  fireEvent.change(await screen.findByLabelText("Plan file path"), { target: { value: "plan.md" } });
  await screen.findByText("Guaardvark agent (on this machine)");
};
const launch = async () => {
  fireEvent.click(screen.getByRole("button", { name: "Launch" }));
  await waitFor(() => expect(launches).toHaveLength(1));
  return launches[0];
};

describe("SwarmPage launch dialog", () => {
  it("leaves both choices to the plugin's config until one is made", async () => {
    await openLaunch();
    expect(screen.getByText("One merge commit for each task.")).toBeInTheDocument();
    const body = await launch();
    expect(body).not.toHaveProperty("integration");
    expect(body).not.toHaveProperty("remove_failed_branches");
  });

  it("sends cherry-pick and the removal of failed branches when chosen", async () => {
    await openLaunch();
    fireEvent.mouseDown(screen.getByRole("combobox", { name: /Bring finished work in by/ }));
    fireEvent.click(await screen.findByRole("option", { name: "Cherry-pick" }));
    fireEvent.click(screen.getByLabelText("Remove failed branches"));
    expect(await launch()).toMatchObject({ integration: "cherry-pick", remove_failed_branches: true });
  });

  it("shows what the plugin's config says", async () => {
    Object.assign(connectivity, { integration: "cherry-pick", remove_failed_branches: true });
    await openLaunch();
    expect(screen.getByText(/added on top of your branch/)).toBeInTheDocument();
    expect(screen.getByLabelText("Remove failed branches")).toBeChecked();
  });
});

describe("SwarmPage with the plugin not running", () => {
  const page = () => render(<MemoryRouter><LayoutProvider><SwarmPage /></LayoutProvider></MemoryRouter>);

  it("starts a stopped plugin from Launch Swarm and opens the launch dialog", async () => {
    Object.assign(service, { online: false, pluginStatus: "stopped" });
    page();
    await screen.findByText(/The Swarm plugin is stopped/);
    const button = (await screen.findAllByRole("button", { name: "Launch Swarm" }))[0];
    expect(button).toBeEnabled();
    fireEvent.click(button);
    await screen.findByLabelText("Plan file path");
    expect(starts).toEqual([{ route: "/swarm", user_start: true }]);
    expect(screen.queryByText(/The Swarm plugin is stopped/)).not.toBeInTheDocument();
  });

  it("starts a stopped plugin from Create New Plan and opens the editor", async () => {
    Object.assign(service, { online: false, pluginStatus: "stopped" });
    page();
    const button = await screen.findByRole("button", { name: "Create New Plan" });
    expect(button).toBeEnabled();
    fireEvent.click(button);
    await waitFor(() => expect(starts).toHaveLength(1));
    await screen.findByDisplayValue("new_plan.md");
  });

  it("says a turned-off plugin is off and turns it on only when asked to", async () => {
    Object.assign(service, { online: false, pluginStatus: "disabled" });
    page();
    await screen.findByText("The Swarm plugin is turned off.");
    fireEvent.click(await screen.findByRole("button", { name: "Launch Your First Swarm" }));
    await screen.findByText(/switched off on the Plugins page/);
    expect(starts).toHaveLength(0);
    const choices = screen.getAllByRole("button", { name: "Turn on and start" });
    fireEvent.click(choices[choices.length - 1]);
    await screen.findByLabelText("Plan file path");
    expect(starts).toEqual([{ route: "/swarm", user_start: true }]);
  });

  it("shows why a start failed and keeps the Start button", async () => {
    Object.assign(service, { online: false, pluginStatus: "stopped", startError: "port 8210 is taken" });
    page();
    fireEvent.click((await screen.findAllByRole("button", { name: "Launch Swarm" }))[0]);
    await screen.findByText("The Swarm plugin did not start: port 8210 is taken");
    expect(screen.queryByLabelText("Plan file path")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Start" })).toBeEnabled();
  });
});
