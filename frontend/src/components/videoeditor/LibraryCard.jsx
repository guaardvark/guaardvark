// The Library card of the Video Editor: the videos, songs and pictures on this
// machine, fetched a page at a time with a search box, so nothing is cut off
// at a fixed count. What a click does is the page's: `onPick(item, kind)`.
// A tile can also be dragged: onto the Cut card, or onto the take's row and
// timeline, where the page decides what the drop does.
import React, { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Box, Button, IconButton, InputAdornment, TextField, Typography } from "@mui/material";
import SearchIcon from "@mui/icons-material/Search";
import CloseIcon from "@mui/icons-material/Close";
import MediaLibraryPanel from "./MediaLibraryPanel";
import { listLibraryPage } from "../../api/videoOverlayService";
import { formatUiError } from "../../utils/uiError";
import { useUiTranslation } from "../../i18n";

const KINDS = ["video", "audio", "image"];

const DRAG_TYPE = "application/x-guaardvark-library";

/** Put a library item on a drag: { id, kind, filename }. */
export const startLibraryDrag = (event, item, kind) => {
  const data = JSON.stringify({ id: item.id, kind, filename: item.filename });
  event.dataTransfer.setData(DRAG_TYPE, data);
  // The same item for drop targets that read the plain JSON form.
  event.dataTransfer.setData("application/json", data);
  event.dataTransfer.effectAllowed = "copy";
};

/** True while a library item is being dragged over (its content is readable only on the drop). */
export const carriesLibraryItem = (event) => Array.from(event?.dataTransfer?.types || []).includes(DRAG_TYPE);

/** The library item a drop carries, or null. */
export const droppedLibraryItem = (event) => {
  try {
    const item = JSON.parse(event.dataTransfer.getData(DRAG_TYPE) || "null");
    return item && item.id != null && KINDS.includes(item.kind) ? item : null;
  } catch {
    return null;
  }
};
const PAGE = 60;
const EMPTY = { items: [], total: 0, hasMore: false };

/**
 * The library's lists, a page at a time. `refresh()` reads the first pages
 * again (after an upload or a render), `more(kind)` adds the next page.
 */
export function useLibraryPages() {
  const [lists, setLists] = useState({ video: EMPTY, audio: EMPTY, image: EMPTY });
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState(null);
  const listsRef = useRef(lists);
  listsRef.current = lists;
  // Only the newest search may write its answer.
  const asked = useRef(0);

  const load = useCallback(async (q) => {
    const mine = ++asked.current;
    setLoading(true);
    try {
      const pages = await Promise.all(KINDS.map((kind) => listLibraryPage(kind, { limit: PAGE, q })));
      if (mine !== asked.current) return;
      setLists(Object.fromEntries(KINDS.map((kind, i) => [kind, pages[i]])));
      setError(null);
    } catch (e) {
      if (mine === asked.current) setError(formatUiError(e));
    } finally {
      if (mine === asked.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => load(query.trim()), query ? 300 : 0);
    return () => clearTimeout(timer);
  }, [query, load]);

  const more = useCallback(async (kind) => {
    const have = listsRef.current[kind];
    const mine = asked.current;
    setLoadingMore(true);
    try {
      const page = await listLibraryPage(kind, { limit: PAGE, offset: have.items.length, q: query.trim() });
      if (mine !== asked.current) return;
      const seen = new Set(have.items.map((item) => item.id));
      setLists((prev) => ({
        ...prev,
        [kind]: { ...page, items: [...have.items, ...page.items.filter((item) => !seen.has(item.id))] },
      }));
    } catch (e) {
      setError(formatUiError(e));
    } finally {
      setLoadingMore(false);
    }
  }, [query]);

  const refresh = useCallback(() => load(query.trim()), [load, query]);

  return { lists, query, setQuery, loading, loadingMore, error, more, refresh };
}

const LibraryCard = ({ library, onPick, note, hint }) => {
  const { t } = useUiTranslation();
  const [kind, setKind] = useState("video");
  const { lists, query, setQuery, loading, loadingMore, error, more } = library;
  const shown = lists[kind];

  const toolbar = (
    <Box sx={{ px: 1, pt: 0.75 }}>
      <TextField
        size="small"
        fullWidth
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder={t("videoEditor.tools.library.search")}
        slotProps={{
          htmlInput: { "aria-label": t("videoEditor.tools.library.search") },
          input: {
            startAdornment: <InputAdornment position="start"><SearchIcon fontSize="small" /></InputAdornment>,
            endAdornment: query ? (
              <InputAdornment position="end">
                <IconButton size="small" aria-label={t("videoEditor.tools.library.clearSearch")} onClick={() => setQuery("")}>
                  <CloseIcon fontSize="small" />
                </IconButton>
              </InputAdornment>
            ) : null,
          },
        }}
      />
      <Typography variant="caption" sx={{ display: "block", mt: 0.5, opacity: 0.7 }}>
        {note || hint}
      </Typography>
      {error && <Alert severity="error" sx={{ mt: 0.5 }}>{error}</Alert>}
    </Box>
  );

  const footer = (
    <Box sx={{ display: "flex", alignItems: "center", gap: 1, mt: 1 }}>
      {shown.hasMore && (
        <Button size="small" variant="outlined" disabled={loadingMore} onClick={() => more(kind)} sx={{ textTransform: "none" }}>
          {t("videoEditor.tools.library.more")}
        </Button>
      )}
      {shown.total > 0 && (
        <Typography variant="caption" sx={{ opacity: 0.6 }}>
          {t("videoEditor.tools.library.showing", { shown: shown.items.length, total: shown.total })}
        </Typography>
      )}
      {!shown.total && (
        <Typography variant="caption" sx={{ opacity: 0.6 }}>
          {t(query ? "videoEditor.tools.library.noMatch" : "videoEditor.tools.library.empty")}
        </Typography>
      )}
    </Box>
  );

  return (
    <Box data-library-card sx={{ height: "100%" }}>
    <MediaLibraryPanel
      onItemDragStart={startLibraryDrag}
      videos={lists.video.items}
      audios={lists.audio.items}
      images={lists.image.items}
      totals={{ video: lists.video.total, audio: lists.audio.total, image: lists.image.total }}
      loading={loading}
      onItemClick={onPick}
      onKindChange={setKind}
      toolbar={toolbar}
      footer={footer}
    />
    </Box>
  );
};

export default LibraryCard;
