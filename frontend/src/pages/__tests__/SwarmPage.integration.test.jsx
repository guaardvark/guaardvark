import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { LayoutProvider } from "../../contexts/LayoutContext";
import SwarmPage from "../SwarmPage";

// Only the network is replaced: the page and the real swarmService run.
const launches = [];
let connectivity;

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
    return answer({ swarms: [], templates: [], count: 0, service_online: true, status: "healthy" });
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
