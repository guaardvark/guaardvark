// frontend/src/components/videoeditor/MediaLibraryPanel.jsx
//
// Owns the Video Editor's left-column Media Library:
//   - tab selection (Video / Audio / Image)
//   - view-mode (grid | list, persisted to localStorage)
//   - folder-drill state (per-tab)
//
// Data flows in from the page (which does the fetching). A page that fetches
// a page at a time passes `totals` (the full count per kind), a `toolbar`
// (its search box) and a `footer` (its "more" button), and hears which kind
// is showing through `onKindChange`.
// Drag-start handlers come in as props so the timeline drop-targets
// stay wired exactly the way the page already expects.
import React, { useEffect, useMemo, useState } from "react";
import {
  Box,
  Paper,
  Tabs,
  Tab,
  Stack,
  CircularProgress,
  IconButton,
  Tooltip,
  Typography,
  Breadcrumbs,
  Link as MuiLink,
} from "@mui/material";
import {
  MovieFilter as VideoIcon,
  GraphicEq as AudioIcon,
  Image as ImageIcon,
  GridView as GridIcon,
  ViewList as ListIcon,
  ArrowBack as ArrowBackIcon,
} from "@mui/icons-material";
import groupByFolder from "./groupByFolder";
import MediaLibraryGrid from "./MediaLibraryGrid";
import MediaLibraryList from "./MediaLibraryList";
import { useUiTranslation } from "../../i18n";

const STORAGE_KEY = "videoEditor.mediaLibraryView";

// Read the persisted view-mode safely. Defaults to grid for first-time
// users — that's what they got before this work landed, so the change
// is invisible until they opt into list mode.
const _readPersistedView = () => {
  try {
    return localStorage.getItem(STORAGE_KEY) === "list" ? "list" : "grid";
  } catch {
    // localStorage can throw in private mode / sandboxed iframes
    return "grid";
  }
};

const _persistView = (mode) => {
  try {
    localStorage.setItem(STORAGE_KEY, mode);
  } catch {
    // Best-effort — losing persistence isn't fatal
  }
};

const MediaLibraryPanel = ({
  videos = [],
  audios = [],
  images = [],
  loading = false,
  onItemClick,
  onItemDragStart,
  selectedIds,
  showKind,
  flat = false,
  totals,
  toolbar,
  footer,
  onKindChange,
}) => {
  const { t } = useUiTranslation();
  const [tabIndex, setTabIndex] = useState(0); // 0=video, 1=audio, 2=image
  const [viewMode, setViewMode] = useState(_readPersistedView);
  // currentFolderId is per-tab; switching tabs resets the drill-in.
  const [currentFolderId, setCurrentFolderId] = useState(null);

  useEffect(() => {
    if (!showKind) return;
    setTabIndex(Math.max(0, ["video", "audio", "image"].indexOf(showKind.kind)));
    setCurrentFolderId(null);
  }, [showKind?.at]);

  useEffect(() => {
    _persistView(viewMode);
  }, [viewMode]);

  // Reset drill-in when the user switches tabs — the active folder
  // belongs to the previous tab's content kind, not this one.
  useEffect(() => {
    setCurrentFolderId(null);
    onKindChange?.(["video", "audio", "image"][tabIndex]);
  }, [tabIndex]);

  // Pick the active list + kind based on tab index. Single source of
  // truth for which list+kind we're rendering.
  const { activeList, activeKind } = useMemo(() => {
    if (tabIndex === 1) return { activeList: audios, activeKind: "audio" };
    if (tabIndex === 2) return { activeList: images, activeKind: "image" };
    return { activeList: videos, activeKind: "video" };
  }, [tabIndex, videos, audios, images]);

  // Group once per (active list, drill state) — feeds both presenters.
  // When drilled in, restrict the grouping to the items in that folder
  // so subfolders inside it (if any) become tiles at the same level.
  const grouping = useMemo(() => {
    // What a search found is shown itself, not the folders it lies in.
    if (flat) return { folders: [], ungrouped: activeList };
    if (currentFolderId == null) {
      return groupByFolder(activeList);
    }
    const inFolder = activeList.filter((it) => it?.folder_id === currentFolderId);
    // The 2-deep sub-folder flatten is deferred; it needs folder.parent_id in the
    // serialization first.
    return { folders: [], ungrouped: inFolder };
  }, [activeList, currentFolderId, flat]);

  // Auto-drill-out guard: if the drilled-into folder no longer has any
  // items in the active list (deleted upstream, list refreshed), pop
  // the breadcrumb back to root rather than render an empty drilldown
  // forever. Fires once per stale-folder event.
  useEffect(() => {
    if (currentFolderId == null) return;
    const stillExists = activeList.some((it) => it?.folder_id === currentFolderId);
    if (!stillExists) setCurrentFolderId(null);
  }, [activeList, currentFolderId]);

  const currentFolder = useMemo(() => {
    if (currentFolderId == null) return null;
    const item = activeList.find((it) => it?.folder_id === currentFolderId && it?.folder);
    return item?.folder ?? null;
  }, [activeList, currentFolderId]);

  const handleFolderOpen = (group) => {
    setCurrentFolderId(group?.folder?.id ?? null);
  };

  const handleBreadcrumbHome = (e) => {
    e?.preventDefault?.();
    setCurrentFolderId(null);
  };

  return (
    <Paper elevation={0} sx={{ width: "100%", height: "100%", display: "flex", flexDirection: "column", minHeight: 0, bgcolor: "transparent", backgroundImage: "none" }}>
      <Tabs
        value={tabIndex}
        onChange={(_, v) => setTabIndex(v)}
        variant="fullWidth"
        sx={{ borderBottom: 1, borderColor: "divider", minHeight: 40 }}
      >
        <Tab
          icon={<VideoIcon fontSize="small" />}
          label={t("videoEditor.media.videoTab", { count: totals?.video ?? videos.length })}
          sx={{ minHeight: 40, textTransform: "none", fontSize: "0.75rem" }}
        />
        <Tab
          icon={<AudioIcon fontSize="small" />}
          label={t("videoEditor.media.audioTab", { count: totals?.audio ?? audios.length })}
          sx={{ minHeight: 40, textTransform: "none", fontSize: "0.75rem" }}
        />
        <Tab
          icon={<ImageIcon fontSize="small" />}
          label={t("videoEditor.media.imageTab", { count: totals?.image ?? images.length })}
          sx={{ minHeight: 40, textTransform: "none", fontSize: "0.75rem" }}
        />
      </Tabs>

      {/* Sub-header: breadcrumb (only when drilled in) + view toggle */}
      <Stack
        direction="row"
        sx={{ alignItems: "center", px: 1, py: 0.5, borderBottom: 1, borderColor: "divider", gap: 1 }}
      >
        <Box sx={{ flex: 1, minWidth: 0 }}>
          {currentFolder ? (
            <Breadcrumbs separator="›" sx={{ fontSize: "0.7rem" }}>
              <MuiLink
                href="#"
                onClick={handleBreadcrumbHome}
                underline="hover"
                sx={{ fontSize: "0.7rem", display: "flex", alignItems: "center", gap: 0.25 }}
              >
                <ArrowBackIcon sx={{ fontSize: 14 }} />
                {t("videoEditor.media.library")}
              </MuiLink>
              <Typography
                variant="caption"
                sx={{
                  fontSize: "0.7rem",
                  fontWeight: 600,
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                  maxWidth: 140,
                }}
                title={currentFolder.name}
              >
                {currentFolder.name}
              </Typography>
            </Breadcrumbs>
          ) : (
            <Typography variant="caption" sx={{ color: "text.secondary", fontSize: "0.7rem" }}>
              {toolbar ? "" : t("videoEditor.media.dragHint")}
            </Typography>
          )}
        </Box>
        <Tooltip title={t("videoEditor.media.gridView")}>
          <IconButton
            size="small"
            color={viewMode === "grid" ? "primary" : "default"}
            onClick={() => setViewMode("grid")}
            aria-label={t("videoEditor.media.gridView")}
          >
            <GridIcon fontSize="small" />
          </IconButton>
        </Tooltip>
        <Tooltip title={t("videoEditor.media.listView")}>
          <IconButton
            size="small"
            color={viewMode === "list" ? "primary" : "default"}
            onClick={() => setViewMode("list")}
            aria-label={t("videoEditor.media.listView")}
          >
            <ListIcon fontSize="small" />
          </IconButton>
        </Tooltip>
      </Stack>

      {toolbar}
      <Box sx={{ flex: 1, p: 1, overflow: "auto" }}>
        {loading && <CircularProgress size={20} />}
        {!loading && viewMode === "grid" && (
          <MediaLibraryGrid
            grouping={grouping}
            kind={activeKind}
            onItemClick={onItemClick}
            onItemDragStart={onItemDragStart}
            selectedIds={selectedIds}
            onFolderOpen={handleFolderOpen}
          />
        )}
        {!loading && viewMode === "list" && (
          <MediaLibraryList
            grouping={grouping}
            kind={activeKind}
            onItemClick={onItemClick}
            onItemDragStart={onItemDragStart}
            selectedIds={selectedIds}
            onFolderOpen={handleFolderOpen}
          />
        )}
        {!loading && footer}
      </Box>
    </Paper>
  );
};

export default MediaLibraryPanel;
