import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";

vi.mock("../../../api", () => ({
  getProjects: vi.fn(async () => []),
  getAvailableModels: vi.fn(async () => []),
}));
vi.mock("../../../api/ruleService", () => ({
  getRules: vi.fn(async () => [{ id: 12, name: "House style", rule_text: "Write in plain English." }]),
}));
vi.mock("../../../api/websiteService", () => ({ getWebsites: vi.fn(async () => []) }));
vi.mock("../../../api/bulkGenerationService", () => ({ generateStructuredCSV: vi.fn(async () => ({})) }));
vi.mock("../../../contexts/UnifiedProgressContext", () => ({
  useUnifiedProgress: () => ({ getProcess: () => null }),
}));

import TaskActionModal, { descriptionToSave, formType, pageCountHelp, newOutputFilename } from "../TaskActionModal";
import { generateStructuredCSV } from "../../../api/bulkGenerationService";
import { translate } from "../../../i18n";

const startCalls = () => global.fetch.mock.calls.filter(([url, init]) => /\/start$/.test(url) && init?.method === "POST");

beforeEach(() => {
  global.fetch = vi.fn(async () => ({ ok: true, json: async () => ({}) }));
  generateStructuredCSV.mockClear();
});

const openNew = (template = { type: "content_generation", name: "Text job" }) => {
  const onSave = vi.fn(async () => ({ id: 99, page_count: 50, output_filename: "out.csv", name: "CSV" }));
  render(<TaskActionModal open taskData={template} onSave={onSave} onClose={() => {}} />);
  return onSave;
};

const typeChips = () => within(screen.getByRole("radiogroup", { name: "Job type" })).getAllByRole("radio");

describe("TaskActionModal job types", () => {
  it("offers Text, Code file and CSV file", () => {
    openNew();
    expect(typeChips().map((chip) => chip.textContent)).toEqual(["Text", "Code file", "CSV file"]);
  });

  it("shows a saved job of a retired type as Text and keeps its stored type", async () => {
    const onSave = vi.fn(async () => ({ id: 4 }));
    render(
      <TaskActionModal
        open
        taskData={{ id: 4, name: "Old analysis", type: "data_analysis", status: "waiting", prompt_text: "Sum it up", description: "" }}
        onSave={onSave}
        onClose={() => {}}
      />,
    );
    expect(screen.getByRole("radio", { name: "Text" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByLabelText(/Prompt/, { selector: "textarea" })).toHaveValue("Sum it up");
    fireEvent.click(screen.getByRole("button", { name: /Save Changes/ }));
    await waitFor(() => expect(onSave).toHaveBeenCalled());
    expect(onSave.mock.calls[0][1]).toMatchObject({ type: "data_analysis", prompt_text: "Sum it up" });
  });
});

describe("TaskActionModal Text job", () => {
  it("needs a prompt", async () => {
    const onSave = openNew();
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    expect(await screen.findByText("Write the prompt the model should answer")).toBeInTheDocument();
    expect(onSave).not.toHaveBeenCalled();
  });

  it("sends the box as prompt_text, keeps the Prompt Rule in workflow_config and starts the job", async () => {
    const onSave = openNew();
    fireEvent.change(screen.getByLabelText(/Prompt/, { selector: "textarea" }), {
      target: { name: "description", value: "A haiku about rain" },
    });
    const rule = screen.getByLabelText(/Prompt Rule/);
    await waitFor(() => expect(rule).not.toBeDisabled());
    fireEvent.keyDown(rule, { key: "ArrowDown" });
    fireEvent.click(await screen.findByRole("option", { name: /House style/ }));
    fireEvent.click(screen.getByRole("button", { name: "Start" }));

    await waitFor(() => expect(startCalls()).toHaveLength(1));
    const payload = onSave.mock.calls[0][1];
    expect(payload).toMatchObject({ type: "content_generation", prompt_text: "A haiku about rain", status: "queued" });
    expect(payload.prompt_rule_id).toBe(12);
    expect(payload).not.toHaveProperty("workflow_config");
    expect(payload.output_filename).toMatch(/^text_\d{8}_\d{4}\.txt$/);
    expect(startCalls()[0][0]).toBe("/api/tasks/99/start");
  });

  it("is kept waiting when it is put on hold", async () => {
    const onSave = openNew();
    fireEvent.change(screen.getByLabelText(/Prompt/, { selector: "textarea" }), {
      target: { name: "description", value: "A haiku about rain" },
    });
    fireEvent.click(screen.getByRole("radio", { name: "On hold" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(onSave).toHaveBeenCalled());
    expect(onSave.mock.calls[0][1].status).toBe("waiting");
    expect(startCalls()).toHaveLength(0);
  });
});

describe("TaskActionModal CSV file job", () => {
  it("creates and starts without a client name", async () => {
    const onSave = openNew({ type: "file_generation", name: "Pages" });
    fireEvent.click(screen.getByRole("button", { name: "Start" }));

    // The start route builds the writer's request from the saved row
    // (backend/services/csv_job.py), which leaves a blank client to the writer.
    await waitFor(() => expect(startCalls()).toHaveLength(1));
    expect(onSave.mock.calls[0][1]).toMatchObject({ type: "file_generation", client_name: "", status: "queued" });
    expect(startCalls()[0][0]).toBe("/api/tasks/99/start");
    expect(generateStructuredCSV).not.toHaveBeenCalled();
  });

  it("says how Pages and the item list combine", () => {
    openNew({ type: "file_generation", name: "Pages" });
    expect(screen.getByText(/each page gets a numbered general topic/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Items/), { target: { value: "Pricing\nHours" } });
    expect(screen.getByText(/50 pages from 2 items/)).toBeInTheDocument();
  });
});

describe("TaskActionModal helpers", () => {
  it("formType files retired types under Text", () => {
    expect(formType("bulk_content_generation")).toBe("content_generation");
    expect(formType("website_analysis")).toBe("content_generation");
    expect(formType("code_generation")).toBe("code_generation");
    expect(formType(undefined)).toBe("file_generation");
  });

  it("pageCountHelp covers each case", () => {
    expect(pageCountHelp(translate, 3, "a\nb\nc")).toBe("One page per item.");
    expect(pageCountHelp(translate, 2, "a\nb\nc")).toBe("Only the first 2 of the 3 items get a page.");
  });

  it("descriptionToSave keeps a description that differs from the saved prompt", () => {
    expect(descriptionToSave({ description: "For the shop", prompt_text: "Old prompt" }, "New prompt")).toBe("For the shop");
    expect(descriptionToSave({ description: "Old prompt", prompt_text: "Old prompt" }, "New prompt")).toBe("New prompt");
    expect(descriptionToSave({ description: "Only a note" }, "New prompt")).toBe("New prompt");
  });

  it("newOutputFilename follows the type unless a name was typed", () => {
    expect(newOutputFilename({ output_filename: "generated_file.jsx" }, "file_generation")).toMatch(/^content_\d{8}_\d{4}\.csv$/);
    expect(newOutputFilename({ output_filename: "mine.py" }, "content_generation")).toBe("mine.py");
  });
});

// Saved jobs as GET /api/tasks returns them: workflow_config_parsed, never workflow_config.
describe("TaskActionModal editing a saved job", () => {
  const openSaved = (task) => {
    const onSave = vi.fn(async () => ({ id: task.id }));
    render(<TaskActionModal open taskData={task} onSave={onSave} onClose={() => {}} />);
    return onSave;
  };
  const save = async (onSave) => {
    fireEvent.click(screen.getByRole("button", { name: /Save Changes/ }));
    await waitFor(() => expect(onSave).toHaveBeenCalled());
    return onSave.mock.calls[0][1];
  };

  it("leaves a scheduled tool job's settings, prompt and rule alone", async () => {
    const onSave = openSaved({
      id: 7, name: "Chat request", type: "tool_call", status: "waiting", description: "From chat",
      workflow_config_parsed: { request: { tool: "generate_image" }, variant: "a" },
    });
    expect(screen.queryByLabelText(/Prompt Rule/)).toBeNull();
    const payload = await save(onSave);
    expect(payload).not.toHaveProperty("workflow_config");
    expect(payload).not.toHaveProperty("prompt_rule_id");
    expect(payload).not.toHaveProperty("prompt_text");
  });

  it("sends a cleared Prompt Rule as null so the server removes it", async () => {
    const onSave = openSaved({
      id: 8, name: "Poem", type: "content_generation", status: "waiting", prompt_text: "A poem", description: "A poem",
      prompt_rule_id: 12, workflow_config_parsed: { prompt_rule_id: 12 },
    });
    const rule = screen.getByLabelText(/Prompt Rule/);
    await waitFor(() => expect(rule).toHaveValue("House style"));
    rule.focus();
    fireEvent.click(await screen.findByRole("button", { name: /Clear/i, hidden: true }));
    const payload = await save(onSave);
    expect(payload.prompt_rule_id).toBeNull();
    expect(payload).not.toHaveProperty("workflow_config");
  });

  it("keeps a description that is not the prompt", async () => {
    const onSave = openSaved({
      id: 9, name: "Pan copy", type: "content_generation", status: "waiting",
      prompt_text: "Describe the pan", description: "For the shop page",
    });
    const payload = await save(onSave);
    expect(payload).toMatchObject({ prompt_text: "Describe the pan", description: "For the shop page" });
  });

  it("saves a finished job as a new one and keeps what the form does not show", async () => {
    const onSave = openSaved({
      id: 11, name: "Pan pages", type: "file_generation", status: "completed", description: "Pans",
      output_filename: "pans.csv", client_id: 3, website_id: 5,
      workflow_config_parsed: { page_count: 12, items: ["Cast iron", "Steel"], model_hint: "kept" },
    });
    expect(screen.getByLabelText(/Items/)).toHaveValue("Cast iron\nSteel");
    fireEvent.click(screen.getByRole("button", { name: "+ New" }));
    await waitFor(() => expect(onSave).toHaveBeenCalled());
    const [id, payload] = onSave.mock.calls[0];
    expect(id).toBeNull();
    expect(payload).toMatchObject({ client_id: 3, website_id: 5, output_filename: "pans.csv", new_file: true, status: "queued" });
    expect(JSON.parse(payload.workflow_config)).toMatchObject({ page_count: 12, items: ["Cast iron", "Steel"], model_hint: "kept" });
  });

  it("shows a running job without a way to save it", () => {
    openSaved({ id: 12, name: "Poem", type: "content_generation", status: "in-progress", prompt_text: "A poem" });
    expect(screen.getByLabelText(/Prompt/, { selector: "textarea" })).toBeDisabled();
    expect(screen.queryByTestId("task-save")).toBeNull();
  });

  it("lets a retired-type job with no prompt be renamed", async () => {
    const onSave = openSaved({ id: 10, name: "Old", type: "custom", status: "waiting", description: "", prompt_text: null });
    fireEvent.change(screen.getByLabelText(/Job name/), { target: { name: "name", value: "Renamed" } });
    const payload = await save(onSave);
    expect(payload).toMatchObject({ name: "Renamed", type: "custom" });
  });
});
