// The Image Edit page's picture: a result takes its place, undo goes back, and a
// run that finishes while another picture is open waits in the strip.
import React from "react";
import { MemoryRouter } from "react-router-dom";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ runs: [], sizes: {}, asked: [] }));
vi.mock("../../api/imageEditService", () => {
  const ok = (data) => Promise.resolve({ data });
  const info = (url) => {
    const [width, height] = api.sizes[url];
    return { url, name: url, width, height, full_width: width, full_height: height, consented: false };
  };
  const made = (mode, image, url, settings) => {
    const run = { id: url, mode, status: "done", created: 1, sources: [image], request: { mode, image, settings },
      result: { image_url: url, width: api.sizes[url][0], height: api.sizes[url][1] } };
    api.runs = [run, ...api.runs];
    return run;
  };
  return {
    getCapabilities: () => ok({ modes: {
      identity: { available: false }, edit: { available: true, engines: [], auto_engine: "qwen-image-edit" },
      expand: { available: true, adds_canvas: true }, background: { available: false }, crop: { available: true, min_side: 16 } } }),
    listRuns: () => ok({ runs: api.runs }),
    importRuns: () => ok({}),
    uploadPhoto: () => ok(info("/up.png")),
    photoInfo: (url) => ok(info(url)),
    turnPhoto: (image, turn) => ok({ runs: [made("turn", image, "/turned.png", { turn })] }),
    cropPhoto: ({ image, settings }) => ok({ runs: [made("crop", image, "/cut.png", settings)] }),
    startRun: (body) => {
      api.asked.push(body);
      const run = { id: "slow", mode: body.mode, status: "running", created: 2, sources: [body.image], request: body, result: null };
      api.runs = [run, ...api.runs];
      return ok({ runs: [run] });
    },
    checkFaces: () => ok({}), cancelRun: () => ok({}), clearRuns: () => ok({}), deleteRun: () => ok({}), recordConsent: () => ok({}),
    retryRun: () => ok({ runs: [] }), saveToLibrary: () => ok({}), uploadMask: () => ok({}),
  };
});
vi.mock("../../components/board", () => ({
  CardWorkspace: ({ cards }) => cards.map((card) => <section key={card.id} aria-label={card.id}>{card.body}</section>),
}));
// jsdom lays nothing out; the stage's own drawing is checked in a browser.
vi.mock("../../components/images/ImageStage", () => ({
  default: ({ photo, before, beforeLabel }) => (
    <>
      <output>{photo ? photo.url : "none"}</output>
      {before && <p>{`${beforeLabel}: ${before.join(" ")}`}</p>}
    </>
  ),
}));
vi.mock("../../components/layout/PageStatus", () => ({
  default: ({ children }) => children, PagePrimaryAction: ({ children }) => children, StatusChip: () => null,
}));
vi.mock("../../components/common/GpuGateBanner", () => ({ default: () => null }));

import ImageEditPage from "../ImageEditPage";

const shown = () => screen.getByRole("status").textContent;
const openPage = async () => {
  render(<MemoryRouter><ImageEditPage /></MemoryRouter>);
  const input = document.querySelector("section[aria-label='picture'] input[type='file']");
  await waitFor(() => expect(screen.getByRole("button", { name: "Crop", pressed: false })).toBeInTheDocument());
  await act(async () => fireEvent.change(input, { target: { files: [new File(["x"], "a.png", { type: "image/png" })] } }));
  await waitFor(() => expect(shown()).toBe("/up.png"));
};
const press = async (name) => act(async () => fireEvent.click(screen.getByRole("button", { name })));

describe("the picture in the middle", () => {
  beforeEach(() => {
    window.localStorage.clear();
    api.runs = [];
    api.sizes = { "/up.png": [400, 300], "/turned.png": [300, 400], "/cut.png": [240, 320], "/edited.png": [400, 300] };
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it("becomes what was made from it, and undo and redo move between them", async () => {
    await openPage();
    await press("Rotate left");
    await waitFor(() => expect(shown()).toBe("/turned.png"));
    await act(async () => fireEvent.keyDown(window, { key: "z", ctrlKey: true }));
    expect(shown()).toBe("/up.png");
    await press(/^Redo/);
    expect(shown()).toBe("/turned.png");
    // A new result after an undo drops what was undone.
    await press(/^Undo/);
    await press("Rotate right (R)");
    await waitFor(() => expect(screen.getByRole("button", { name: /^Redo/ })).toBeDisabled());
  });

  it("is left alone by an edit of a picture that is no longer there", async () => {
    await openPage();
    await press("Edit the photo");
    fireEvent.change(screen.getByLabelText("What to change"), { target: { value: "a red door" } });
    await press("Apply edit");
    await press("Rotate left");
    await waitFor(() => expect(shown()).toBe("/turned.png"));
    api.runs = api.runs.map((r) => (r.id === "slow" ? { ...r, status: "done", result: { image_url: "/edited.png" } } : r));
    await waitFor(() => expect(screen.getByText(/A new picture is ready/)).toBeInTheDocument(), { timeout: 4000 });
    expect(shown()).toBe("/turned.png");
    await press(/a red door/);
    await waitFor(() => expect(shown()).toBe("/edited.png"));
  });

  it("made by putting faces on a scene is compared with the scene and can be run again", async () => {
    api.sizes["/placed.png"] = [300, 400];
    api.runs = [{ id: "placed", mode: "identity", status: "done", created: 3, sources: ["/me.png"],
      request: { mode: "identity", image: "/me.png", scene: "/scene.png", prompt: "at the lanes", settings: { face: 2, weight: 1 } },
      result: { image_url: "/placed.png", stage: "faces",
        likeness: { people: [{ person: 1, band: "strong", score: 0.8, faces_with_likeness: 2 }] } } }];
    await openPage();
    await press(/at the lanes/);
    await waitFor(() => expect(shown()).toBe("/placed.png"));
    expect(screen.getByText("Likeness 0.80: strong")).toBeInTheDocument();
    expect(screen.queryByText(/went onto 2 people/)).not.toBeInTheDocument();
    await press("Compare with the picture it was made from");
    expect(screen.getByText("Scene: /scene.png")).toBeInTheDocument();
    await press("Run again");
    const { scene, settings } = api.asked.at(-1);
    expect(scene).toBe("/scene.png");
    expect(settings).toMatchObject({ face: 2, weight: 1, seed: expect.any(Number) });
  });
});
