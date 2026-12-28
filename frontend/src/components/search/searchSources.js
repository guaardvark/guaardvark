// Where global search looks. Pages and Settings are matched here in the
// browser; Files, Media and Memories ask the local API. Every source returns
// hits of one shape: { group, id, label, sublabel, to }.
import axios from "axios";
import { create } from "zustand";
import brand from "../../config/brand";
import { buildNavCatalog, filterCatalog, hrefForItem, NAV_CHROME } from "../../config/navCatalog";
import { hasStudio, pageOffered } from "../../config/profile";
import { useAppStore } from "../../stores/useAppStore";
import { extensionNavGroups } from "../../extensions";
import { translate } from "../../i18n";
import { navigationLabel } from "../../i18n/navigation";
import { parseLesson } from "../settings/memoryLesson";
import { SETTINGS_INDEX } from "./settingsIndex";

export const SEARCH_GROUPS = Object.freeze(["pages", "settings", "files", "media", "memories"]);

// The one dialog's open state, so any page or menu can open it. Every open
// request, even while it is already open, bumps focusRequest so the dialog
// puts the cursor back in its field.
export const useGlobalSearchStore = create((set) => ({
  open: false,
  focusRequest: 0,
  openSearch: () => set((state) => ({ open: true, focusRequest: state.focusRequest + 1 })),
  closeSearch: () => set({ open: false }),
}));

export const openGlobalSearch = () => useGlobalSearchStore.getState().openSearch();

// Words people type for a page that its name does not contain.
const PAGE_KEYWORDS = {
  dashboard: ["home", "overview"],
  chat: ["conversation", "ask", "talk"],
  files: ["documents", "upload", "folders", "library"],
  media: ["images", "pictures", "videos", "gallery", "library"],
  notes: ["sticky", "notes"],
  "image-gen": ["picture", "generate", "create image", "text to image"],
  "image-edit": ["edit picture", "inpaint", "outpaint", "background", "retouch"],
  "image-to-3d": ["3d model", "mesh", "glb"],
  upscaling: ["upscale", "enlarge", "sharpen", "4k", "8k", "resolution"],
  infographic: ["chart", "diagram"],
  "video-gen": ["clip", "animate", "text to video", "image to video"],
  "video-editor": ["cut", "trim", "edit video", "timeline", "video text", "titles", "captions", "subtitles", "overlay"],
  "video-gif": ["gif", "animated"],
  audio: ["music", "song", "sound", "voice", "narration", "speech", "tts"],
  varkvid: ["explainer", "narrated video", "script"],
  "music-video": ["song video", "beat"],
  "long-take": ["camera move", "one shot", "continuous"],
  "film-crew": ["short film", "movie", "script", "storyboard"],
  cast: ["lora", "character", "face", "training"],
  jobs: ["tasks", "queue", "schedule"],
  activity: ["history", "log"],
  "code-editor": ["code", "editor", "programming"],
  swarm: ["coding agents", "worktrees"],
  "agent-memory": ["memories", "remember"],
  "agent-tools": ["tools"],
  rules: ["prompts", "system prompt", "instructions"],
  plugins: ["comfyui", "services", "start", "stop"],
  connections: ["mcp", "integrations"],
  settings: ["preferences", "options", "configuration"],
  upload: ["import", "upload"],
  "bulk-import": ["import folder"],
  "dev-tools": ["diagnostics", "system"],
};

/**
 * The pages the menus list for this profile and navigation style: the same
 * catalog SoftwareNav builds, and in the sidebar only the listed pages.
 */
export function visibleSearchCatalog(profile, navChrome = NAV_CHROME.SOFTWARE) {
  const catalog = filterCatalog(
    buildNavCatalog(extensionNavGroups(), brand.navCatalog, brand.workspaces),
    profile?.hidden_routes,
    hasStudio(profile),
  );
  return navChrome === NAV_CHROME.SIDEBAR ? catalog.filter((item) => item.listed !== false) : catalog;
}

const fold = (text) => String(text || "").toLocaleLowerCase();
const words = (text) => fold(text).split(/[^\p{L}\p{N}]+/u).filter(Boolean);

// A typed word matches the start of a word in the text, after dropping a
// common ending, so "upscale" finds "Upscaling" and "images" finds "image".
const stem = (word) => {
  if (word.length <= 4) return word;
  const ending = ["ing", "es", "ed", "e", "s"].find((end) => word.endsWith(end) && word.length - end.length >= 3);
  return ending ? word.slice(0, -ending.length) : word;
};

/** 0 when the label starts with the query, 1 when it holds every word, 2 for keywords, null for no match. */
export function matchScore(query, label, keywords = []) {
  const typed = words(query);
  if (typed.length === 0) return null;
  const labelText = fold(label);
  if (labelText.startsWith(fold(query).trim())) return 0;
  const holds = (hay) => typed.every((word) => hay.some((candidate) => candidate.startsWith(stem(word))));
  if (holds(words(label))) return 1;
  if (holds(keywords.flatMap(words))) return 2;
  return null;
}

const ranked = (scored) =>
  scored
    .filter((entry) => entry.score !== null)
    .sort((a, b) => a.score - b.score)
    .map((entry) => entry.hit);

/** Pages in `catalog` (already filtered to what the menus show) that match `q`. */
export function searchPages(q, catalog = []) {
  return ranked(
    catalog
      .filter((item) => item.kind === "page" && item.path)
      .map((item) => {
        const label = navigationLabel(item.label, item);
        return {
          score: matchScore(q, label, [item.label, ...(PAGE_KEYWORDS[item.id] || [])]),
          hit: {
            group: "pages",
            id: `page:${item.id}`,
            label,
            sublabel: item.sidebarGroup ? navigationLabel(item.sidebarGroup) : "",
            to: hrefForItem(item),
          },
        };
      }),
  );
}

/** Settings panels whose label or keywords match `q`. */
export function searchSettings(q, studio = true) {
  return ranked(
    SETTINGS_INDEX.filter((entry) => studio || !/^settings-(generation|voice)/.test(entry.anchor)).map((entry) => {
      const label = translate(entry.label);
      return {
        score: matchScore(q, label, entry.keywords),
        hit: {
          group: "settings",
          id: `setting:${entry.anchor}`,
          label,
          sublabel: translate("search.settingsSublabel"),
          to: `/settings#${entry.anchor}`,
        },
      };
    }),
  );
}

// The Library folder a file belongs to. The browse row's folder_path names it;
// the storage path need not (generated media sits in an images/ subdirectory
// of its folder), so the path's directory is only a fallback for an older
// backend that does not send folder_path.
const folderOfDoc = (doc) => {
  if (doc.folder_path !== undefined) return String(doc.folder_path || "").replace(/^\/+|\/+$/g, "");
  const parts = String(doc.path || "").split("/").filter(Boolean);
  return parts.slice(0, -1).join("/");
};

/**
 * Library files whose name, or what they were made from, matches `q`, in every
 * folder. With mediaOnly the pictures, video and sound (opened on the Media
 * page); without it everything else (opened on the Files page), so the two
 * groups never list the same file. A hit opens the window of its folder.
 */
export async function searchFiles(q, { mediaOnly = false, limit = 20 } = {}) {
  const params = { path: "/", recursive: "1", q, limit: String(limit), fields: "light" };
  if (mediaOnly) params.media_only = "1";
  else params.kinds = "other";
  const response = await axios.get("/api/files/browse", { params });
  const documents = response?.data?.data?.documents || [];
  const page = mediaOnly && pageOffered(useAppStore.getState().profile, "/images") ? "/images" : "/documents";
  const group = mediaOnly ? "media" : "files";
  return documents.map((doc) => {
    const folder = folderOfDoc(doc);
    return {
      group,
      id: `${group}:${doc.id}`,
      label: doc.filename || doc.name || "",
      sublabel: folder || translate("search.topLevel"),
      to: folder ? `${page}?open=${encodeURIComponent(`/${folder}`)}` : page,
    };
  });
}

const shorten = (text, max) => (text.length > max ? `${text.slice(0, max - 1).trimEnd()}…` : text);

/**
 * Active agent memories whose text or tags match `q`, the ones Agent Memory
 * lists by default; a hit opens Agent Memory searched for `q`. A lesson shows
 * its title, as it does there.
 */
export async function searchMemories(q, { limit = 8 } = {}) {
  const response = await axios.get("/api/memory", { params: { search: q, status: "active", limit: String(limit) } });
  const memories = response?.data?.memories || [];
  return memories.map((memory) => ({
    group: "memories",
    id: `memory:${memory.id}`,
    label: shorten((parseLesson(memory)?.title ?? String(memory.content || "")).replace(/\s+/g, " ").trim(), 90),
    sublabel: translate("search.memorySublabel"),
    to: `/agents/memory?search=${encodeURIComponent(q)}`,
  }));
}
