import { describe, it, expect, vi, beforeEach } from "vitest";
import axios from "axios";
import { translate } from "../../../i18n";
import { NAV_CHROME } from "../../../config/navCatalog";
import {
  matchScore,
  searchFiles,
  searchMemories,
  searchPages,
  searchSettings,
  visibleSearchCatalog,
} from "../searchSources";
import { SETTINGS_INDEX } from "../settingsIndex";

// The core catalog, whatever a distribution's brand.jsx carries, and no extensions.
vi.mock("../../../config/brand", async (importOriginal) => {
  const actual = await importOriginal();
  const { CORE_NAV_CATALOG, WORKSPACES } = await import("../../../config/navCatalog");
  const brand = { ...actual.default, navCatalog: CORE_NAV_CATALOG, workspaces: WORKSPACES };
  return { ...actual, brand, default: brand };
});
vi.mock("../../../extensions", async (importOriginal) => ({
  ...(await importOriginal()),
  extensionNavGroups: () => [],
}));
vi.mock("axios", () => ({ default: { get: vi.fn() } }));

const paths = (hits) => hits.map((hit) => hit.to);

describe("searchPages", () => {
  it("finds Video Gen and Video Editor for 'video'", () => {
    const hits = searchPages("video", visibleSearchCatalog(null));
    expect(paths(hits)).toEqual(expect.arrayContaining(["/video", "/video-editor"]));
    expect(hits.every((hit) => hit.group === "pages")).toBe(true);
  });

  it("leaves out pages the profile hides", () => {
    const hits = searchPages("video", visibleSearchCatalog({ hidden_routes: ["/video-editor", "/video-to-gif"] }));
    expect(paths(hits)).toContain("/video");
    expect(paths(hits)).not.toContain("/video-editor");
    expect(paths(hits)).not.toContain("/video-to-gif");
  });

  it("offers only the sidebar's listed pages when the sidebar is the menu", () => {
    expect(paths(searchPages("import", visibleSearchCatalog(null, NAV_CHROME.SOFTWARE)))).toContain("/upload");
    expect(paths(searchPages("import", visibleSearchCatalog(null, NAV_CHROME.SIDEBAR)))).not.toContain("/upload");
  });

  it("finds Upscaling for 'upscale'", () => {
    expect(searchPages("upscale", visibleSearchCatalog(null))[0]?.to).toBe("/upscaling");
  });

  it("returns nothing for an empty query", () => {
    expect(searchPages("   ", visibleSearchCatalog(null))).toEqual([]);
  });
});

describe("searchSettings", () => {
  it("links 'api key' to the API key panel", () => {
    expect(searchSettings("api key")).toContainEqual(expect.objectContaining({ to: "/settings#settings-api-key" }));
  });

  it("ignores case", () => {
    expect(paths(searchSettings("API KEY"))).toContain("/settings#settings-api-key");
    expect(paths(searchSettings("Network"))).toContain("/settings#settings-network-access");
  });

  it("matches on keywords as well as the label", () => {
    expect(paths(searchSettings("microphone"))).toContain("/settings#settings-voice-voice");
    expect(paths(searchSettings("backup"))).toContain("/settings#settings-data");
  });

  it("has an English label for every panel", () => {
    for (const entry of SETTINGS_INDEX) {
      expect(translate(entry.label)).not.toBe(entry.label);
    }
  });
});

describe("matchScore", () => {
  it("ranks a label that starts with the query first", () => {
    expect(matchScore("video", "Video Gen")).toBe(0);
    expect(matchScore("video", "Music Video")).toBe(1);
    expect(matchScore("song", "Audio Studio", ["song"])).toBe(2);
    expect(matchScore("zzz", "Audio Studio", ["song"])).toBeNull();
  });
});

describe("searchFiles", () => {
  beforeEach(() => {
    axios.get.mockReset();
  });

  it("searches every folder for files that are not media and opens their folder on the Files page (path fallback when folder_path is missing)", async () => {
    axios.get.mockResolvedValue({
      data: { data: { documents: [{ id: 7, filename: "spec.pdf", path: "Projects/Specs/spec.pdf" }] } },
    });
    const hits = await searchFiles("spec");
    const [url, { params }] = axios.get.mock.calls[0];
    expect(url).toBe("/api/files/browse");
    expect(params).toMatchObject({ path: "/", recursive: "1", q: "spec", limit: "20", kinds: "other" });
    expect(params.media_only).toBeUndefined();
    expect(hits).toEqual([
      { group: "files", id: "files:7", label: "spec.pdf", sublabel: "Projects/Specs", to: "/documents?open=%2FProjects%2FSpecs" },
    ]);
  });

  it("opens the folder the file belongs to, not the directory it is stored in", async () => {
    axios.get.mockResolvedValue({
      data: {
        data: {
          documents: [{
            id: 12,
            filename: "ImageGen_001.png",
            path: "Images/ImageBatch_030/images/ImageGen_001.png",
            folder_path: "Images/ImageBatch_030",
          }],
        },
      },
    });
    const [hit] = await searchFiles("ImageGen", { mediaOnly: true });
    expect(hit.sublabel).toBe("Images/ImageBatch_030");
    expect(hit.to).toBe("/images?open=%2FImages%2FImageBatch_030");
  });

  it("treats a null folder_path as the top level even when the path has directories", async () => {
    axios.get.mockResolvedValue({
      data: { data: { documents: [{ id: 5, filename: "b.txt", path: "stored/b.txt", folder_path: null }] } },
    });
    const [hit] = await searchFiles("b");
    expect(hit).toMatchObject({ to: "/documents", sublabel: translate("search.topLevel") });
  });

  it("asks for media only and opens media on the Media page", async () => {
    axios.get.mockResolvedValue({ data: { data: { documents: [{ id: 3, filename: "a.png", path: "a.png" }] } } });
    const hits = await searchFiles("a", { mediaOnly: true });
    expect(axios.get.mock.calls[0][1].params).toMatchObject({ media_only: "1" });
    expect(hits[0]).toMatchObject({ group: "media", to: "/images", sublabel: translate("search.topLevel") });
  });

  it("rejects when the request fails, for the dialog to report", async () => {
    axios.get.mockRejectedValue(new Error("offline"));
    await expect(searchFiles("x")).rejects.toThrow("offline");
  });
});

describe("searchMemories", () => {
  beforeEach(() => {
    axios.get.mockReset();
  });

  it("asks for active memories, shows a lesson's title rather than its JSON and opens Agent Memory searched for the query", async () => {
    axios.get.mockResolvedValue({
      data: {
        memories: [
          { id: 1, type: "lesson", content: JSON.stringify({ title: "Render at 720p first", steps: ["a"] }) },
          { id: 2, type: "fact", content: "Prefers  short\nanswers" },
          { id: 3, source: "lesson_summary", content: JSON.stringify({ steps: ["b"] }) },
        ],
      },
    });
    const hits = await searchMemories("render");
    expect(axios.get).toHaveBeenCalledWith("/api/memory", { params: { search: "render", status: "active", limit: "8" } });
    expect(hits.map((hit) => hit.label)).toEqual([
      "Render at 720p first",
      "Prefers short answers",
      translate("settingsMemory.untitledLesson"),
    ]);
    expect(hits[0].to).toBe("/agents/memory?search=render");
  });
});
