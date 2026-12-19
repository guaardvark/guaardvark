// Guards the header rule: every page's main button sits in the header's primary slot and its Layout button in the actions slot.
import React from "react";
import fs from "node:fs";
import path from "node:path";
import { describe, it, expect } from "vitest";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import PageLayout from "../PageLayout";
import { PagePrimaryAction } from "../PageStatus";
import ResetSettingsButton from "../ResetSettingsButton";

const PAGES_DIR = path.resolve(__dirname, "../../../pages");

// Pages that still deviate stay listed with a reason, so the rule cannot drift unnoticed.
const KNOWN_EXCEPTIONS = {
  // Being rewritten on another branch; list it again once that lands.
  "LongTakePage.jsx": "rewrite in progress on another branch",
};

// Pages the rule applies to only in part, with the reason.
const NO_PRIMARY = {
  "CastMemberPage.jsx": "a character's page has no single main job; its buttons belong to the card they act on",
};
const NO_LAYOUT_BUTTON = {
  "StickyNotesPage.jsx": "a free-form note board with its own layout-mode control",
};

const PAGES = [
  "SwarmPage.jsx",
  "TaskPage.jsx",
  "AudioFoundryPage.jsx",
  "MusicVideoPage.jsx",
  "LongTakePage.jsx",
  "VideoToGifPage.jsx",
  "ImageEditPage.jsx",
  "UpscalingPage.jsx",
  "FileGenerationPage.jsx",
  "TrainingPage.jsx",
  "AutoresearchPage.jsx",
  "OutreachPage.jsx",
  "ConnectionsPage.jsx",
  "StickyNotesPage.jsx",
  "VideoEditorPage.jsx",
  "CastMemberPage.jsx",
  "ImageTo3DPage.jsx",
  "FilmCrewPage.jsx",
  "BatchImageGeneratorPage.jsx",
  "VarkVidPage.jsx",
  "VideoGeneratorPage.jsx",
];

// Every listed page must also carry a Layout button: a card board (CardWorkspace), a Reset button, or the Video Editor's own Layout menu; all portal into the actions slot.
const LAYOUT_SOURCE = /<CardWorkspace|<ResetSettingsButton|<LayoutMenuButton/;

// The page source without comments ({/* */} blocks, whole-line // and /* */ comments), so a commented-out button does not count. Strings like "image/*" are left alone.
const stripComments = (code) =>
  code
    .replace(/\{\s*\/\*[\s\S]*?\*\/\s*\}/g, "")
    .replace(/^[ \t]*\/\*[\s\S]*?\*\/[ \t]*$/gm, "")
    .replace(/^[ \t]*\/\/.*$/gm, "");
const read = (name) => stripComments(fs.readFileSync(path.join(PAGES_DIR, name), "utf8"));

describe("header slots", () => {
  it("puts the primary action and the layout button in their own slots", () => {
    render(
      <MemoryRouter>
        <PageLayout title="Example">
          <PagePrimaryAction>
            <button type="button">Make</button>
          </PagePrimaryAction>
          <ResetSettingsButton onReset={() => {}} />
        </PageLayout>
      </MemoryRouter>,
    );
    const primary = document.querySelector('[data-slot="primary"]');
    const actions = document.querySelector('[data-slot="actions"]');
    expect(primary).not.toBeNull();
    expect(actions).not.toBeNull();
    expect(primary.contains(screen.getByRole("button", { name: "Make" }))).toBe(true);
    expect(actions.contains(primary)).toBe(false);
  });
});

describe("pages keep their main action in the header", () => {
  PAGES.forEach((name) => {
    const run = KNOWN_EXCEPTIONS[name] || NO_PRIMARY[name] ? it.skip : it;
    run(`${name} renders its main action through PagePrimaryAction`, () => {
      // Exactly one: a page with two primaries fails. A page whose button depends on its mode still has one element.
      expect(read(name).match(/<PagePrimaryAction>/g) || []).toHaveLength(1);
    });
  });

  PAGES.forEach((name) => {
    const run = KNOWN_EXCEPTIONS[name] || NO_LAYOUT_BUTTON[name] ? it.skip : it;
    run(`${name} has a Layout button in the header's actions slot`, () => {
      expect(read(name)).toMatch(LAYOUT_SOURCE);
    });
  });
});
