import { describe, it, expect } from "vitest";
import {
  CORE_NAV_CATALOG,
  NAV_CHROME,
  SIDEBAR_GROUPS,
  catalogToNavGroups,
  mergeSidebarGroups,
  filterCatalog,
  buildNavCatalog,
  pathIsActive,
  longestActivePath,
  matchCatalogItem,
  hrefForItem,
  navChromeWidth,
  pinnedItems,
  toolsForWorkspace,
  visibleWorkspaces,
  workspaceBadge,
} from "../navCatalog";
import { spacing } from "../../theme/tokens";

const listedPaths = (groups) =>
  groups.flatMap((group) => group.items.map((item) => [group.label, item.text, item.path, item.badge || null]));

describe("catalogToNavGroups", () => {
  const groups = catalogToNavGroups(CORE_NAV_CATALOG);

  it("projects the sidebar groups and items in catalog order", () => {
    expect(groups.map((group) => group.label)).toEqual([...SIDEBAR_GROUPS]);
    expect(listedPaths(groups)).toEqual([
      ["Main", "Dashboard", "/", null],
      ["Main", "Chat", "/chat", null],
      ["Main", "Files", "/documents", null],
      ["Main", "Media", "/images", null],
      ["Main", "Notes", "/notes", null],
      ["Studio", "Image Gen", "/batch-images", null],
      ["Studio", "Image Edit", "/image-edit", null],
      ["Studio", "3D", "/image-to-3d", null],
      ["Studio", "Upscaling", "/upscaling", null],
      ["Studio", "Infographic", "/infographic", null],
      ["Studio", "Video Gen", "/video", null],
      ["Studio", "Video Editor", "/video-editor", null],
      ["Studio", "Video Text", "/video-text-overlay", null],
      ["Studio", "Video to GIF", "/video-to-gif", null],
      ["Studio", "Audio Studio", "/audio", null],
      ["Studio", "VarkVid", "/varkvid", null],
      ["Studio", "Music Video", "/music-video", null],
      ["Studio", "Long Take", "/long-take", null],
      ["Studio", "Film Crew", "/film-crew", null],
      ["Studio", "Cast & LoRA", "/cast", null],
      ["Work", "Clients", "/clients", null],
      ["Work", "Projects", "/projects", null],
      ["Work", "Websites", "/websites", null],
      ["Work", "Social Accounts", "/social/accounts", null],
      ["Work", "Social Posts", "/social/posts", null],
      ["Work", "Outreach", "/outreach", null],
      ["Work", "File Gen", "/file-generation", null],
      ["Work", "Content Output", "/content-library", null],
      ["Work", "Jobs", "/tasks", null],
      ["Work", "Activity", "/activity", null],
      ["Code", "Code Editor", "/code-editor", null],
      ["Code", "Swarm", "/swarm", null],
      ["Code", "System Map", "/system-map", null],
      ["Code", "Self-Improvement", "/self-improvement", "pendingFixes"],
      ["Agents", "Agents", "/agents", null],
      ["Agents", "Agent Memory", "/agents/memory", null],
      ["Agents", "Agent Tools", "/tools", null],
      ["Agents", "Rules & Prompts", "/rules", null],
      ["Agents", "Autoresearch", "/autoresearch", null],
      ["Agents", "Approvals", "/approvals", "pendingApprovals"],
      ["System", "Plugins", "/plugins", null],
      ["System", "Connections", "/connections", null],
      ["System", "Settings", "/settings", null],
    ]);
  });

  it("does not list software-only pages or actions in the sidebar", () => {
    const paths = new Set(groups.flatMap((group) => group.items.map((item) => item.path)));
    expect(paths.has("/training")).toBe(false);
    expect(paths.has("/voice-chat")).toBe(false);
    expect(paths.has("/upload")).toBe(false);
    expect(paths.has("/dev-tools")).toBe(false);
    expect(paths.has("/wordpress/sites")).toBe(false);
    expect(paths.has("/progress-test")).toBe(false);
  });

  it("keeps an icon on every listed item", () => {
    for (const group of groups) {
      for (const item of group.items) {
        expect(item.icon).toBeTruthy();
      }
    }
  });
});

describe("mergeSidebarGroups", () => {
  const brandGroups = catalogToNavGroups(CORE_NAV_CATALOG);
  const labels = (groups) => groups.map((group) => group.label);

  it("returns the brand groups untouched when there are no extensions", () => {
    expect(mergeSidebarGroups(brandGroups, [])).toBe(brandGroups);
  });

  it("places an extension's own group above the last brand group", () => {
    const merged = mergeSidebarGroups(brandGroups, [
      { label: "Acme", items: [{ text: "Reports", path: "/acme" }] },
    ]);
    expect(labels(merged)).toEqual(["Main", "Studio", "Work", "Code", "Agents", "Acme", "System"]);
  });

  it("adds items to a brand group of the same label without changing the input", () => {
    const merged = mergeSidebarGroups(brandGroups, [
      { label: "System", items: [{ text: "Remote", path: "/remote" }] },
      { label: "Studio", items: [{ text: "Worlds", path: "/worlds" }] },
    ]);
    expect(labels(merged)).toEqual([...SIDEBAR_GROUPS]);
    expect(merged.at(-1).items.at(-1).path).toBe("/remote");
    expect(merged[1].items.at(-1).path).toBe("/worlds");
    expect(brandGroups.at(-1).items.some((item) => item.path === "/remote")).toBe(false);
  });

  it("lists a group first when it asks for the top, and joins same-label groups", () => {
    const merged = mergeSidebarGroups(brandGroups, [
      { label: "Field", placement: "top", items: [{ text: "Jobs", path: "/field/jobs" }] },
      { label: "Field", items: [{ text: "Crews", path: "/field/crews" }] },
    ]);
    expect(labels(merged)[0]).toBe("Field");
    expect(merged[0].items.map((item) => item.path)).toEqual(["/field/jobs", "/field/crews"]);
    expect(labels(merged).slice(1)).toEqual([...SIDEBAR_GROUPS]);
  });
});

describe("filterCatalog", () => {
  it("unlists hidden paths without dropping actions", () => {
    const filtered = filterCatalog(CORE_NAV_CATALOG, ["/notes", "/clients"]);
    const paths = filtered.filter((item) => item.kind === "page").map((item) => item.path);
    expect(paths).not.toContain("/notes");
    expect(paths).not.toContain("/clients");
    expect(filtered.some((item) => item.id === "system-metrics")).toBe(true);
    expect(catalogToNavGroups(filtered).some((group) => group.label === "Main")).toBe(true);
    expect(catalogToNavGroups(filtered).find((group) => group.label === "Main").items.map((i) => i.path)).not.toContain("/notes");
  });
});

describe("buildNavCatalog", () => {
  it("prepends extension items so they list ahead of core", () => {
    const catalog = buildNavCatalog([
      { label: "Acme", items: [{ text: "Reports", path: "/acme", icon: "x" }] },
    ]);
    expect(catalog[0]).toMatchObject({ path: "/acme", sidebarGroup: "Acme", workspace: "system" });
    const groups = catalogToNavGroups(catalog);
    expect(groups[0].label).toBe("Acme");
    expect(groups[1].label).toBe("Main");
  });

  it("projects a brand-supplied catalog and workspace list", () => {
    const workspaces = [{ id: "field", label: "Field" }, { id: "office", label: "Office" }];
    const core = [
      { id: "jobs", kind: "page", listed: true, path: "/jobs", label: "Jobs", sidebarGroup: "Field", workspace: "field" },
      { id: "team", kind: "page", listed: true, path: "/team", label: "Team", sidebarGroup: "Office", workspace: "office" },
    ];
    const catalog = buildNavCatalog(
      [{ label: "Acme", items: [{ text: "Reports", path: "/acme", icon: "x" }] }],
      core,
      workspaces,
    );
    expect(catalog.map((item) => item.id)).toEqual(["ext:/acme", "jobs", "team"]);
    expect(catalog[0].workspace).toBe("office");
    expect(visibleWorkspaces(catalog, workspaces).map((w) => w.id)).toEqual(["field", "office"]);
  });

  it("maps an extension group named after a workspace onto that workspace", () => {
    const catalog = buildNavCatalog([
      { label: "Studio", items: [{ text: "LUT Lab", path: "/lut", icon: "x" }] },
    ]);
    expect(catalog[0].workspace).toBe("studio");
  });
});

describe("pathIsActive and matchCatalogItem", () => {
  it("does not let /video swallow /video-editor", () => {
    expect(pathIsActive("/video", "/video-editor")).toBe(false);
    expect(pathIsActive("/video", "/video")).toBe(true);
    expect(pathIsActive("/video", "/video/abc")).toBe(true);
    expect(matchCatalogItem(CORE_NAV_CATALOG, "/video-editor").id).toBe("video-editor");
    expect(matchCatalogItem(CORE_NAV_CATALOG, "/video").id).toBe("video-gen");
  });

  it("prefers the longer nested path", () => {
    expect(matchCatalogItem(CORE_NAV_CATALOG, "/documents/bulk-import").id).toBe("bulk-import");
    expect(matchCatalogItem(CORE_NAV_CATALOG, "/cast/42").id).toBe("cast");
  });

  it("lets a pinned page without a workspace keep the enclosing workspace active", () => {
    const catalog = [
      ...CORE_NAV_CATALOG,
      { id: "alerts", kind: "page", path: "/documents/alerts", label: "Alerts", pinned: true, listed: false },
    ];
    expect(matchCatalogItem(catalog, "/documents/alerts").id).toBe("files");
    expect(pinnedItems(catalog).map((item) => item.id)).toEqual(["settings", "alerts"]);
  });

  it("lights only the longest listed path, so a parent stays dark on its child page", () => {
    const paths = ["/agents", "/agents/memory", "/documents", "/documents/bulk-import"];
    expect(longestActivePath(paths, "/agents/memory")).toBe("/agents/memory");
    expect(longestActivePath(paths, "/agents")).toBe("/agents");
    expect(longestActivePath(paths, "/agents/mcp")).toBe("/agents");
    expect(longestActivePath(paths, "/documents/bulk-import")).toBe("/documents/bulk-import");
    expect(longestActivePath(paths, "/settings")).toBe(null);
  });

  it("treats /dashboard as the dashboard item", () => {
    expect(pathIsActive("/", "/dashboard")).toBe(true);
    expect(matchCatalogItem(CORE_NAV_CATALOG, "/dashboard").id).toBe("dashboard");
    expect(hrefForItem(matchCatalogItem(CORE_NAV_CATALOG, "/"))).toBe("/dashboard");
  });
});

describe("navChromeWidth", () => {
  it("is zero for software chrome and the rail width for the sidebar", () => {
    expect(navChromeWidth(NAV_CHROME.SOFTWARE, true)).toBe(0);
    expect(navChromeWidth(NAV_CHROME.SOFTWARE, false)).toBe(0);
    expect(navChromeWidth(NAV_CHROME.SIDEBAR, true)).toBe(spacing.sidebarExpanded);
    expect(navChromeWidth(NAV_CHROME.SIDEBAR, false)).toBe(spacing.sidebarCollapsed);
    expect(navChromeWidth(undefined, false)).toBe(spacing.sidebarCollapsed);
  });
});

describe("workspaces", () => {
  it("orders studio tools generate-then-produce", () => {
    expect(toolsForWorkspace(CORE_NAV_CATALOG, "studio").map((item) => item.id)).toEqual([
      "video-gen",
      "image-gen",
      "image-edit",
      "infographic",
      "upscaling",
      "image-to-3d",
      "audio",
      "varkvid",
      "video-editor",
      "video-text",
      "video-gif",
      "long-take",
      "film-crew",
      "cast",
      "music-video",
    ]);
  });

  it("places previously unlisted pages in a workspace", () => {
    const byId = Object.fromEntries(CORE_NAV_CATALOG.map((item) => [item.id, item]));
    expect(byId["voice-chat"].workspace).toBe("chat");
    expect(byId.training.workspace).toBe("agents");
    expect(byId.upload.workspace).toBe("library");
    expect(byId["dev-tools"].workspace).toBe("system");
    expect(byId["wordpress-sites"].workspace).toBe("work");
  });

  it("drops empty workspaces after a profile hides their only tools", () => {
    const codePages = ["/code-editor", "/swarm", "/system-map", "/self-improvement"];
    expect(visibleWorkspaces(filterCatalog(CORE_NAV_CATALOG, codePages)).map((w) => w.id)).not.toContain("code");
    // Creator hides the editor, the map and self-improvement but keeps Swarm.
    const creator = filterCatalog(CORE_NAV_CATALOG, ["/code-editor", "/system-map", "/self-improvement"]);
    expect(toolsForWorkspace(creator, "code").map((item) => item.id)).toEqual(["swarm"]);
  });

  it("gathers the code pages in the Code workspace, in strip order", () => {
    expect(toolsForWorkspace(CORE_NAV_CATALOG, "code").map((item) => item.id)).toEqual([
      "code-editor",
      "swarm",
      "system-map",
      "self-improvement",
    ]);
  });

  it("puts the social pages next to WordPress in Work", () => {
    expect(toolsForWorkspace(CORE_NAV_CATALOG, "work").map((item) => item.id)).toEqual([
      "clients",
      "projects",
      "websites",
      "wordpress-sites",
      "wordpress-pages",
      "social-accounts",
      "social-posts",
      "jobs",
      "activity",
      "outreach",
    ]);
  });

  it("rolls tool badges up to the workspace", () => {
    expect(workspaceBadge(CORE_NAV_CATALOG, "agents", { pendingApprovals: 3 })).toBe(3);
    expect(workspaceBadge(CORE_NAV_CATALOG, "home", { pendingApprovals: 3 })).toBe(0);
    expect(workspaceBadge(CORE_NAV_CATALOG, "code", { pendingFixes: 2, pendingApprovals: 3 })).toBe(2);
  });
});
