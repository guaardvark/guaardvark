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

import TaskActionModal, { formType, pageCountHelp, promptJobConfig, newOutputFilename } from "../TaskActionModal";
import { generateStructuredCSV } from "../../../api/bulkGenerationService";
import { translate } from "../../../i18n";

const startCalls = () => global.fetch.mock.calls.filter(([url, init]) => /\/start$/.test(url) && init?.method === "POST");

beforeEach(() => {
  global.fetch = vi.fn(async () => ({ ok: true, json: async () => ({}) }));
  generateStructuredCSV.mockClear();
});

const openNew = (template = { type: "content_generation", name: "Text job", auto_start_job: true }) => {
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
    fireEvent.click(screen.getByRole("button", { name: /Create and start/ }));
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
    fireEvent.click(screen.getByRole("button", { name: /Create and start/ }));

    await waitFor(() => expect(startCalls()).toHaveLength(1));
    const payload = onSave.mock.calls[0][1];
    expect(payload).toMatchObject({ type: "content_generation", prompt_text: "A haiku about rain", status: "queued" });
    expect(JSON.parse(payload.workflow_config)).toEqual({ prompt_rule_id: 12 });
    expect(payload.output_filename).toMatch(/^text_\d{8}_\d{4}\.txt$/);
    expect(startCalls()[0][0]).toBe("/api/tasks/99/start");
  });

  it("waits for Start when \"Start when created\" is off", async () => {
    const onSave = openNew();
    fireEvent.change(screen.getByLabelText(/Prompt/, { selector: "textarea" }), {
      target: { name: "description", value: "A haiku about rain" },
    });
    fireEvent.click(screen.getByRole("switch", { name: "Start when created" }));
    fireEvent.click(screen.getByRole("button", { name: "Create job" }));

    await waitFor(() => expect(onSave).toHaveBeenCalled());
    expect(onSave.mock.calls[0][1].status).toBe("waiting");
    expect(startCalls()).toHaveLength(0);
  });
});

describe("TaskActionModal CSV file job", () => {
  it("creates and starts without a client name", async () => {
    const onSave = openNew({ type: "file_generation", name: "Pages", auto_start_job: true });
    fireEvent.click(screen.getByRole("button", { name: /Create and start/ }));

    // The start route builds the writer's request from the saved row
    // (backend/services/csv_job.py), which leaves a blank client to the writer.
    await waitFor(() => expect(startCalls()).toHaveLength(1));
    expect(onSave.mock.calls[0][1]).toMatchObject({ type: "file_generation", client_name: "", status: "queued" });
    expect(startCalls()[0][0]).toBe("/api/tasks/99/start");
    expect(generateStructuredCSV).not.toHaveBeenCalled();
  });

  it("says how Pages and the item list combine", () => {
    openNew({ type: "file_generation", name: "Pages", auto_start_job: true });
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

  it("promptJobConfig keeps other settings and drops a cleared rule", () => {
    expect(promptJobConfig('{"keep":1,"prompt_rule_id":3}', null)).toBe('{"keep":1}');
    expect(promptJobConfig(null, null)).toBeNull();
    expect(promptJobConfig({ keep: 1 }, 5)).toBe('{"keep":1,"prompt_rule_id":5}');
  });

  it("newOutputFilename follows the type unless a name was typed", () => {
    expect(newOutputFilename({ output_filename: "generated_file.jsx" }, "file_generation")).toMatch(/^content_\d{8}_\d{4}\.csv$/);
    expect(newOutputFilename({ output_filename: "mine.py" }, "content_generation")).toBe("mine.py");
  });
});
