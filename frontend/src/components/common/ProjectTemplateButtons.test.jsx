import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { LoadTemplateButton, SaveTemplateButton } from "./ProjectTemplateButtons";
import * as service from "../../api/projectTemplateService";

vi.mock("../../api/projectTemplateService", async (original) => ({
  ...(await original()),
  checkProjectTemplate: vi.fn(),
  fetchProjectTemplate: vi.fn(),
  saveTemplateFile: vi.fn(),
}));

const showMessage = vi.fn();
vi.mock("./SnackbarProvider", () => ({ useSnackbar: () => ({ showMessage }) }));

const fileOf = (text, name = "night-tram.gvtemplate.json") => {
  const file = new File([text], name, { type: "application/json" });
  file.text = () => Promise.resolve(text);
  return file;
};

const pick = (file) => {
  const input = screen.getByTestId("load-template").querySelector("input[type=file]");
  fireEvent.change(input, { target: { files: [file] } });
};

beforeEach(() => vi.clearAllMocks());

describe("LoadTemplateButton", () => {
  it("hands over the checked template and shows what this machine does differently", async () => {
    const template = { kind: "music_video", name: "Night Tram", cuts: [] };
    service.checkProjectTemplate.mockResolvedValue({ template, notices: ["Z-Image is not installed here."] });
    const onLoaded = vi.fn();
    const { rerender } = render(<LoadTemplateButton kind="music_video" loaded={null} onLoaded={onLoaded} />);
    pick(fileOf(JSON.stringify({ format: "guaardvark-project-template" })));
    await waitFor(() => expect(onLoaded).toHaveBeenCalledWith(template, expect.anything()));
    expect(service.checkProjectTemplate).toHaveBeenCalledWith("music_video", { format: "guaardvark-project-template" });
    rerender(<LoadTemplateButton kind="music_video" loaded={template} onLoaded={onLoaded} />);
    expect(screen.getByTestId("loaded-template")).toHaveTextContent("Template: Night Tram");
    expect(screen.getByTestId("template-notice")).toHaveTextContent("Z-Image is not installed here.");
    fireEvent.click(screen.getByLabelText("Stop using this template"));
    expect(onLoaded).toHaveBeenLastCalledWith(null, null);
  });

  it("says what is wrong with a refused file and loads nothing", async () => {
    service.checkProjectTemplate.mockRejectedValue({
      response: { data: { error: "This template was saved by a newer Guaardvark." } },
    });
    const onLoaded = vi.fn();
    render(<LoadTemplateButton kind="long_take" loaded={null} onLoaded={onLoaded} />);
    pick(fileOf("{}"));
    expect(await screen.findByTestId("template-problem")).toHaveTextContent("saved by a newer Guaardvark");
    expect(onLoaded).not.toHaveBeenCalled();
  });

  it("answers a file that is not JSON without asking the backend", async () => {
    const onLoaded = vi.fn();
    render(<LoadTemplateButton kind="film" loaded={null} onLoaded={onLoaded} />);
    pick(fileOf("INT. ROOM. Hi.", "script.txt"));
    expect(await screen.findByTestId("template-problem")).toHaveTextContent("script.txt is not a Guaardvark project template.");
    expect(service.checkProjectTemplate).not.toHaveBeenCalled();
    expect(onLoaded).not.toHaveBeenCalled();
  });
});

describe("SaveTemplateButton", () => {
  it("downloads the project's template under the backend's file name", async () => {
    service.fetchProjectTemplate.mockResolvedValue({ template: { kind: "film" }, filename: "last-tram.gvtemplate.json" });
    render(<SaveTemplateButton kind="film" id={7} label />);
    fireEvent.click(screen.getByText("Save as template"));
    await waitFor(() => expect(service.saveTemplateFile).toHaveBeenCalledWith({ kind: "film" }, "last-tram.gvtemplate.json"));
    expect(service.fetchProjectTemplate).toHaveBeenCalledWith("film", 7);
    expect(showMessage).toHaveBeenCalledWith("Template saved as last-tram.gvtemplate.json", "success");
  });

  it("shows the backend's reason when the template cannot be saved", async () => {
    service.fetchProjectTemplate.mockRejectedValue({ response: { data: { error: "not_found" } } });
    render(<SaveTemplateButton kind="music_video" id={3} />);
    fireEvent.click(screen.getByLabelText("Save as template"));
    await waitFor(() => expect(showMessage).toHaveBeenCalledWith("not_found", "error"));
    expect(service.saveTemplateFile).not.toHaveBeenCalled();
  });
});
