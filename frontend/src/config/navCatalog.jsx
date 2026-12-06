// Canonical navigation catalog. Sidebar and the software workspace chrome
// both project this list; profiles hide by path; extensions prepend groups.
// A brand supplies its own catalog and workspace list through config/brand.jsx
// (`navCatalog`, `workspaces`); the helpers below take those as arguments and
// default to the core lists.
import React from "react";
import { spacing } from "../theme/tokens";

import DashboardIcon from "@mui/icons-material/Dashboard";
import ViewInArIcon from "@mui/icons-material/ViewInAr";
import ChatBubbleOutlineIcon from "@mui/icons-material/ChatBubbleOutlineOutlined";
import ArticleIcon from "@mui/icons-material/Article";
import FolderIcon from "@mui/icons-material/Folder";
import LanguageIcon from "@mui/icons-material/Language";
import RuleFolderIcon from "@mui/icons-material/RuleFolder";
import SettingsIcon from "@mui/icons-material/Settings";
import AccountBoxIcon from "@mui/icons-material/AccountBox";
import PetsIcon from "@mui/icons-material/Pets";
import ImageIcon from "@mui/icons-material/Image";
import GraphicEqIcon from "@mui/icons-material/GraphicEq";
import CodeIcon from "@mui/icons-material/Code";
import LibraryBooksIcon from "@mui/icons-material/LibraryBooks";
import BuildIcon from "@mui/icons-material/Build";
import SmartToyIcon from "@mui/icons-material/SmartToy";
import StickyNote2Icon from "@mui/icons-material/StickyNote2";
import ExtensionIcon from "@mui/icons-material/Extension";
import HubIcon from "@mui/icons-material/Hub";
import RuleIcon from "@mui/icons-material/Rule";
import HiveIcon from "@mui/icons-material/Hive";
import CampaignIcon from "@mui/icons-material/Campaign";
import TextFieldsIcon from "@mui/icons-material/TextFields";
import GifBoxIcon from "@mui/icons-material/GifBox";
import QueueIcon from "@mui/icons-material/Queue";
import MonitorHeartIcon from "@mui/icons-material/MonitorHeart";
import MovieCreationIcon from "@mui/icons-material/MovieCreation";
import MovieFilterIcon from "@mui/icons-material/MovieFilter";
import LocalMoviesIcon from "@mui/icons-material/LocalMovies";
import MusicVideoIcon from "@mui/icons-material/MusicVideo";
import LinearScaleIcon from "@mui/icons-material/LinearScale";
import BubbleChartIcon from "@mui/icons-material/BubbleChart";
import HealingIcon from "@mui/icons-material/Healing";
import ScienceIcon from "@mui/icons-material/Science";
import PhotoLibraryIcon from "@mui/icons-material/PhotoLibrary";
import VideoCameraBackIcon from "@mui/icons-material/VideoCameraBack";
import InsertChartOutlinedIcon from "@mui/icons-material/InsertChartOutlined";
import AutoFixHighIcon from "@mui/icons-material/AutoFixHigh";
import FaceRetouchingNaturalIcon from "@mui/icons-material/FaceRetouchingNatural";
import RecordVoiceOverIcon from "@mui/icons-material/RecordVoiceOver";
import MicNoneIcon from "@mui/icons-material/MicNone";
import SchoolIcon from "@mui/icons-material/School";
import UploadFileIcon from "@mui/icons-material/UploadFile";
import DriveFolderUploadIcon from "@mui/icons-material/DriveFolderUpload";
import WebAssetIcon from "@mui/icons-material/WebAsset";
import AlternateEmailIcon from "@mui/icons-material/AlternateEmail";
import DynamicFeedIcon from "@mui/icons-material/DynamicFeed";
import DescriptionIcon from "@mui/icons-material/Description";
import BugReportIcon from "@mui/icons-material/BugReport";
import BarChartIcon from "@mui/icons-material/BarChart";
import DesktopWindowsIcon from "@mui/icons-material/DesktopWindows";
import MemoryIcon from "@mui/icons-material/Memory";

export const NAV_CHROME = Object.freeze({
  SIDEBAR: "sidebar",
  SOFTWARE: "software",
});

export const SIDEBAR_GROUPS = Object.freeze([
  "Main",
  "Studio",
  "Work",
  "Code",
  "Agents",
  "System",
]);

export const WORKSPACES = Object.freeze([
  { id: "home", label: "Home" },
  { id: "chat", label: "Chat" },
  { id: "studio", label: "Studio" },
  { id: "library", label: "Library" },
  { id: "code", label: "Code" },
  { id: "work", label: "Work" },
  { id: "agents", label: "Agents" },
  { id: "system", label: "System" },
]);

const page = (entry) => ({
  listed: true,
  kind: "page",
  stripOrder: 100,
  ...entry,
});

const softwarePage = (entry) => page({ listed: false, ...entry });

const action = (entry) => ({
  listed: false,
  kind: "action",
  ...entry,
});

export const CORE_NAV_CATALOG = Object.freeze([
  page({
    id: "dashboard",
    path: "/",
    label: "Dashboard",
    icon: <DashboardIcon />,
    sidebarGroup: "Main",
    menu: "View",
    workspace: "home",
    stripOrder: 10,
  }),
  page({
    id: "chat",
    path: "/chat",
    label: "Chat",
    icon: <ChatBubbleOutlineIcon />,
    sidebarGroup: "Main",
    menu: "Chat",
    workspace: "chat",
    stripOrder: 10,
  }),
  page({
    id: "files",
    path: "/documents",
    label: "Files",
    icon: <ArticleIcon />,
    sidebarGroup: "Main",
    menu: "Library",
    workspace: "library",
    stripOrder: 10,
  }),
  page({
    id: "media",
    path: "/images",
    label: "Media",
    icon: <PhotoLibraryIcon />,
    sidebarGroup: "Main",
    menu: "Library",
    workspace: "library",
    stripOrder: 20,
  }),
  page({
    id: "notes",
    path: "/notes",
    label: "Notes",
    icon: <StickyNote2Icon />,
    sidebarGroup: "Main",
    menu: "Library",
    workspace: "home",
    stripOrder: 20,
  }),

  page({
    id: "image-gen",
    path: "/batch-images",
    label: "Image Gen",
    icon: <ImageIcon />,
    sidebarGroup: "Studio",
    menu: "Studio",
    workspace: "studio",
    stripOrder: 20,
  }),
  page({
    id: "image-edit",
    path: "/image-edit",
    label: "Image Edit",
    icon: <FaceRetouchingNaturalIcon />,
    sidebarGroup: "Studio",
    menu: "Studio",
    workspace: "studio",
    stripOrder: 25,
  }),
  page({
    id: "image-to-3d",
    path: "/image-to-3d",
    label: "3D",
    icon: <ViewInArIcon />,
    sidebarGroup: "Studio",
    menu: "Studio",
    workspace: "studio",
    stripOrder: 45,
  }),
  page({
    id: "upscaling",
    path: "/upscaling",
    label: "Upscaling",
    icon: <AutoFixHighIcon />,
    sidebarGroup: "Studio",
    menu: "Studio",
    workspace: "studio",
    stripOrder: 40,
  }),
  page({
    id: "infographic",
    path: "/infographic",
    label: "Infographic",
    icon: <InsertChartOutlinedIcon />,
    sidebarGroup: "Studio",
    menu: "Studio",
    workspace: "studio",
    stripOrder: 30,
  }),
  page({
    id: "video-gen",
    path: "/video",
    label: "Video Gen",
    icon: <VideoCameraBackIcon />,
    sidebarGroup: "Studio",
    menu: "Studio",
    workspace: "studio",
    stripOrder: 10,
  }),
  page({
    id: "video-editor",
    path: "/video-editor",
    label: "Video Editor",
    icon: <MovieFilterIcon />,
    sidebarGroup: "Studio",
    menu: "Studio",
    workspace: "studio",
    stripOrder: 60,
  }),
  page({
    id: "video-text",
    path: "/video-text-overlay",
    label: "Video Text",
    icon: <TextFieldsIcon />,
    sidebarGroup: "Studio",
    menu: "Studio",
    workspace: "studio",
    stripOrder: 70,
  }),
  page({
    id: "video-gif",
    path: "/video-to-gif",
    label: "Video to GIF",
    icon: <GifBoxIcon />,
    sidebarGroup: "Studio",
    menu: "Studio",
    workspace: "studio",
    stripOrder: 75,
  }),
  page({
    id: "audio",
    path: "/audio",
    label: "Audio Studio",
    icon: <GraphicEqIcon />,
    sidebarGroup: "Studio",
    menu: "Studio",
    workspace: "studio",
    stripOrder: 50,
  }),
  page({
    id: "varkvid",
    path: "/varkvid",
    label: "VarkVid",
    icon: <MovieCreationIcon />,
    sidebarGroup: "Studio",
    menu: "Studio",
    workspace: "studio",
    stripOrder: 58,
  }),
  page({
    id: "music-video",
    path: "/music-video",
    label: "Music Video",
    icon: <MusicVideoIcon />,
    sidebarGroup: "Studio",
    menu: "Studio",
    workspace: "studio",
    stripOrder: 100,
  }),
  page({
    id: "long-take",
    path: "/long-take",
    label: "Long Take",
    icon: <LinearScaleIcon />,
    sidebarGroup: "Studio",
    menu: "Studio",
    workspace: "studio",
    stripOrder: 78,
  }),
  page({
    id: "film-crew",
    path: "/film-crew",
    label: "Film Crew",
    icon: <LocalMoviesIcon />,
    sidebarGroup: "Studio",
    menu: "Studio",
    workspace: "studio",
    stripOrder: 80,
  }),
  page({
    id: "cast",
    path: "/cast",
    label: "Cast & LoRA",
    icon: <AccountBoxIcon />,
    sidebarGroup: "Studio",
    menu: "Studio",
    workspace: "studio",
    stripOrder: 90,
  }),

  page({
    id: "clients",
    path: "/clients",
    label: "Clients",
    icon: <AccountBoxIcon />,
    sidebarGroup: "Work",
    menu: "Work",
    workspace: "work",
    stripOrder: 10,
  }),
  page({
    id: "projects",
    path: "/projects",
    label: "Projects",
    icon: <FolderIcon />,
    sidebarGroup: "Work",
    menu: "Work",
    workspace: "work",
    stripOrder: 20,
  }),
  page({
    id: "websites",
    path: "/websites",
    label: "Websites",
    icon: <LanguageIcon />,
    sidebarGroup: "Work",
    menu: "Work",
    workspace: "work",
    stripOrder: 30,
  }),
  // Next to WordPress Sites and Pages (40, 50) in the Work bar; listed in the
  // sidebar too, which has no WordPress entries.
  page({
    id: "social-accounts",
    path: "/social/accounts",
    label: "Social Accounts",
    icon: <AlternateEmailIcon />,
    sidebarGroup: "Work",
    menu: "Work",
    workspace: "work",
    stripOrder: 52,
  }),
  page({
    id: "social-posts",
    path: "/social/posts",
    label: "Social Posts",
    icon: <DynamicFeedIcon />,
    sidebarGroup: "Work",
    menu: "Work",
    workspace: "work",
    stripOrder: 54,
  }),
  page({
    id: "outreach",
    path: "/outreach",
    label: "Outreach",
    icon: <CampaignIcon />,
    sidebarGroup: "Work",
    menu: "Work",
    workspace: "work",
    stripOrder: 80,
  }),
  page({
    id: "filegen",
    path: "/file-generation",
    label: "File Gen",
    icon: <PetsIcon />,
    sidebarGroup: "Work",
    menu: "Agents",
    workspace: "agents",
    stripOrder: 60,
  }),
  page({
    id: "csvgen",
    path: "/content-library",
    label: "Content Output",
    icon: <LibraryBooksIcon />,
    sidebarGroup: "Work",
    menu: "Library",
    workspace: "library",
    stripOrder: 30,
  }),
  page({
    id: "jobs",
    path: "/tasks",
    label: "Jobs",
    icon: <QueueIcon />,
    sidebarGroup: "Work",
    menu: "Work",
    workspace: "work",
    stripOrder: 60,
  }),
  page({
    id: "activity",
    path: "/activity",
    label: "Activity",
    icon: <MonitorHeartIcon />,
    sidebarGroup: "Work",
    menu: "Work",
    workspace: "work",
    stripOrder: 70,
  }),

  page({
    id: "code-editor",
    path: "/code-editor",
    label: "Code Editor",
    icon: <CodeIcon />,
    sidebarGroup: "Code",
    menu: "View",
    workspace: "code",
    stripOrder: 10,
  }),
  page({
    id: "swarm",
    path: "/swarm",
    label: "Swarm",
    icon: <HiveIcon />,
    sidebarGroup: "Code",
    menu: "Agents",
    workspace: "code",
    stripOrder: 20,
  }),
  page({
    id: "system-map",
    path: "/system-map",
    label: "System Map",
    icon: <BubbleChartIcon />,
    sidebarGroup: "Code",
    menu: "View",
    workspace: "code",
    stripOrder: 30,
  }),
  page({
    id: "self-improvement",
    path: "/self-improvement",
    label: "Self-Improvement",
    icon: <HealingIcon />,
    sidebarGroup: "Code",
    menu: "Agents",
    workspace: "code",
    stripOrder: 40,
    badge: "pendingFixes",
  }),

  page({
    id: "agents",
    path: "/agents",
    label: "Agents",
    icon: <SmartToyIcon />,
    sidebarGroup: "Agents",
    menu: "Agents",
    workspace: "agents",
    stripOrder: 10,
  }),
  page({
    id: "agent-memory",
    path: "/agents/memory",
    label: "Agent Memory",
    icon: <MemoryIcon />,
    sidebarGroup: "Agents",
    menu: "Agents",
    workspace: "agents",
    stripOrder: 15,
  }),
  page({
    id: "agent-tools",
    path: "/tools",
    label: "Agent Tools",
    icon: <BuildIcon />,
    sidebarGroup: "Agents",
    menu: "Agents",
    workspace: "agents",
    stripOrder: 20,
  }),
  page({
    id: "rules",
    path: "/rules",
    label: "Rules & Prompts",
    icon: <RuleFolderIcon />,
    sidebarGroup: "Agents",
    menu: "Agents",
    workspace: "agents",
    stripOrder: 80,
  }),
  page({
    id: "autoresearch",
    path: "/autoresearch",
    label: "Autoresearch",
    icon: <ScienceIcon />,
    sidebarGroup: "Agents",
    menu: "Agents",
    workspace: "agents",
    stripOrder: 50,
  }),
  page({
    id: "approvals",
    path: "/approvals",
    label: "Approvals",
    icon: <RuleIcon />,
    sidebarGroup: "Agents",
    menu: "Agents",
    workspace: "agents",
    stripOrder: 70,
    badge: "pendingApprovals",
  }),

  page({
    id: "plugins",
    path: "/plugins",
    label: "Plugins",
    icon: <ExtensionIcon />,
    sidebarGroup: "System",
    menu: "View",
    workspace: "system",
    stripOrder: 20,
  }),
  page({
    id: "connections",
    path: "/connections",
    label: "Connections",
    icon: <HubIcon />,
    sidebarGroup: "System",
    menu: "View",
    workspace: "system",
    stripOrder: 30,
  }),
  page({
    id: "settings",
    path: "/settings",
    label: "Settings",
    icon: <SettingsIcon />,
    sidebarGroup: "System",
    menu: "File",
    workspace: "system",
    stripOrder: 10,
    pinned: true,
  }),

  softwarePage({
    id: "voice-chat",
    path: "/voice-chat",
    label: "Voice",
    icon: <RecordVoiceOverIcon />,
    sidebarGroup: "Main",
    menu: "Chat",
    workspace: "chat",
    stripOrder: 20,
  }),
  softwarePage({
    id: "training",
    path: "/training",
    label: "Training",
    icon: <SchoolIcon />,
    sidebarGroup: "Agents",
    menu: "Agents",
    workspace: "agents",
    stripOrder: 30,
  }),
  softwarePage({
    id: "upload",
    path: "/upload",
    label: "Import",
    icon: <UploadFileIcon />,
    sidebarGroup: "Main",
    menu: "File",
    workspace: "library",
    stripOrder: 40,
  }),
  softwarePage({
    id: "bulk-import",
    path: "/documents/bulk-import",
    label: "Bulk Import",
    icon: <DriveFolderUploadIcon />,
    sidebarGroup: "Main",
    menu: "File",
    workspace: "library",
    stripOrder: 50,
  }),
  softwarePage({
    id: "wordpress-sites",
    path: "/wordpress/sites",
    label: "WordPress Sites",
    icon: <WebAssetIcon />,
    sidebarGroup: "Work",
    menu: "Work",
    workspace: "work",
    stripOrder: 40,
  }),
  softwarePage({
    id: "wordpress-pages",
    path: "/wordpress/pages",
    label: "WordPress Pages",
    icon: <DescriptionIcon />,
    sidebarGroup: "Work",
    menu: "Work",
    workspace: "work",
    stripOrder: 50,
  }),
  softwarePage({
    id: "dev-tools",
    path: "/dev-tools",
    label: "System Dashboard",
    icon: <BugReportIcon />,
    sidebarGroup: "System",
    menu: "View",
    workspace: "system",
    stripOrder: 50,
  }),

  action({
    id: "system-metrics",
    label: "System Metrics",
    icon: <BarChartIcon />,
    menu: "View",
  }),
  action({
    id: "agent-screen",
    label: "Agent Screen",
    icon: <DesktopWindowsIcon />,
    menu: "View",
  }),
  // The global microphone, just left of the floating chat it talks to.
  action({
    id: "voice-mic",
    label: "Voice",
    icon: <MicNoneIcon />,
    menu: "View",
  }),
  // Opens the floating chat from the workspace bar, after the pinned pages.
  action({
    id: "floating-chat",
    label: "Floating chat",
    icon: <ChatBubbleOutlineIcon />,
    menu: "View",
  }),
]);

/**
 * Horizontal space the current chrome occupies on the left of the canvas.
 * Software chrome is a top bar, so this is 0.
 */
export function navChromeWidth(chrome, sidebarExpanded) {
  if (chrome === NAV_CHROME.SOFTWARE) return 0;
  return sidebarExpanded ? spacing.sidebarExpanded : spacing.sidebarCollapsed;
}

/**
 * Where a catalog item should navigate. `/` is the profile landing redirect,
 * so Dashboard always opens the unlisted `/dashboard` alias.
 */
export function hrefForItem(item) {
  if (!item?.path) return "/dashboard";
  return item.path === "/" ? "/dashboard" : item.path;
}

/**
 * Active-state for a catalog path. Requires a `/` boundary after the prefix
 * so `/video` does not light up on `/video-editor`.
 */
export function pathIsActive(itemPath, pathname) {
  if (itemPath === "/") {
    return pathname === "/" || pathname === "/dashboard";
  }
  return pathname === itemPath || pathname.startsWith(`${itemPath}/`);
}

/**
 * The single path among `paths` that should be lit for `pathname`: the
 * longest one that is active, so `/agents` stays dark on `/agents/memory`
 * when both are listed. Returns null when none matches.
 */
export function longestActivePath(paths, pathname) {
  let best = null;
  for (const path of paths) {
    if (!path || !pathIsActive(path, pathname)) continue;
    if (best === null || path.length > best.length) best = path;
  }
  return best;
}

/**
 * Longest matching page in the catalog for `pathname`. Pages without a
 * `workspace` (a pure pin such as a notifications button) do not drive the
 * workspace bar, so their route keeps the enclosing workspace highlighted.
 */
export function matchCatalogItem(catalog, pathname) {
  let best = null;
  let bestLength = -1;
  for (const item of catalog) {
    if (item.kind !== "page" || !item.path || !item.workspace) continue;
    if (pathIsActive(item.path, pathname) && item.path.length > bestLength) {
      best = item;
      bestLength = item.path.length;
    }
  }
  return best;
}

/**
 * Turn extension `navGroups` into catalog entries, prepended so they list
 * ahead of core the same way Sidebar concatenates groups today.
 */
export function buildNavCatalog(
  extensionGroups = [],
  core = CORE_NAV_CATALOG,
  workspaces = WORKSPACES,
) {
  const extras = [];
  const fallbackWorkspace = workspaces[workspaces.length - 1]?.id || "system";
  for (const group of extensionGroups) {
    const workspace =
      workspaces.find((w) => w.label === group.label)?.id || fallbackWorkspace;
    for (const item of group.items || []) {
      extras.push({
        id: `ext:${item.path}`,
        path: item.path,
        label: item.text,
        icon: item.icon,
        sidebarGroup: group.label,
        menu: group.label,
        workspace,
        listed: true,
        kind: "page",
        badge: item.badge,
        stripOrder: 100,
      });
    }
  }
  return extras.length ? [...extras, ...core] : core;
}

/** Drop catalog entries whose path the profile hides. Actions have no path. */
export function filterCatalog(catalog, hiddenRoutes = []) {
  if (!hiddenRoutes || hiddenRoutes.length === 0) return catalog;
  const hidden = new Set(hiddenRoutes);
  return catalog.filter((item) => !item.path || !hidden.has(item.path));
}

/**
 * Sidebar projection: listed pages, grouped in first-seen `sidebarGroup` order.
 * Pass CORE_NAV_CATALOG for the brand groups; callers still prepend extension
 * groups the same way Sidebar always has.
 */
export function catalogToNavGroups(catalog) {
  const groups = [];
  const indexByLabel = new Map();

  for (const item of catalog) {
    if (item.kind !== "page" || item.listed === false) continue;
    let group = indexByLabel.get(item.sidebarGroup);
    if (!group) {
      group = { label: item.sidebarGroup, items: [] };
      indexByLabel.set(item.sidebarGroup, group);
      groups.push(group);
    }
    const navItem = { text: item.label, icon: item.icon, path: item.path };
    if (item.badge) navItem.badge = item.badge;
    group.items.push(navItem);
  }

  return groups;
}

/**
 * Sidebar placement for extension groups. A group labelled like one of the
 * brand's groups adds its items to the end of that group. Any other group
 * sits just above the brand's last group, which holds settings, unless it
 * sets `placement: "top"`: a vertical whose pages are the product lists first.
 */
export function mergeSidebarGroups(brandGroups, extensionGroups = []) {
  if (!extensionGroups.length) return brandGroups;
  const merged = brandGroups.map((group) => ({ ...group, items: [...group.items] }));
  const top = [];
  const middle = [];
  const byLabel = new Map(merged.map((group) => [group.label, group]));
  for (const group of extensionGroups) {
    const items = group.items || [];
    const existing = byLabel.get(group.label);
    if (existing) {
      existing.items.push(...items);
      continue;
    }
    const added = { label: group.label, items: [...items] };
    byLabel.set(group.label, added);
    (group.placement === "top" ? top : middle).push(added);
  }
  const tail = merged.length > 1 ? merged.slice(-1) : [];
  const head = merged.length > 1 ? merged.slice(0, -1) : merged;
  return [...top, ...head, ...middle, ...tail];
}

/** Pages pinned to the right of the workspace bar, in catalog order. */
export function pinnedItems(catalog) {
  return catalog.filter((item) => item.kind === "page" && item.pinned && item.path);
}

export function toolsForWorkspace(catalog, workspaceId) {
  return catalog
    .filter((item) => item.kind === "page" && item.workspace === workspaceId)
    .slice()
    .sort((a, b) => (a.stripOrder ?? 100) - (b.stripOrder ?? 100));
}

export function visibleWorkspaces(catalog, workspaces = WORKSPACES) {
  return workspaces.filter((workspace) => toolsForWorkspace(catalog, workspace.id).length > 0);
}

export function workspaceBadge(catalog, workspaceId, badgeCounts = {}) {
  return toolsForWorkspace(catalog, workspaceId).reduce((sum, item) => {
    if (!item.badge) return sum;
    return sum + (badgeCounts[item.badge] || 0);
  }, 0);
}
