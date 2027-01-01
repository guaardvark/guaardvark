// The Library card of the Video Editor: the videos, songs and pictures on this
// machine, fetched a page at a time with a search box, so nothing is cut off
// at a fixed count. What a click does is the page's: `onPick(item, kind)`.
// A tile can also be dragged onto the timeline, the Cut card or the take's row.
// Ctrl-click and Shift-click pick several, and a drag of one of them carries
// them all, in the order they were picked.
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
const DRAG_ALL = "application/x-guaardvark-library-all";
// While something is dragged only its types can be read, so its kind is one of them.
const dragKind = (kind) => `application/x-guaardvark-library-${kind}`;

/** Put a library item on a drag: { id, kind, filename }; `all`, the items dragged with it, itself included. */
export const startLibraryDrag = (event, item, kind, all = null) => {
  const plain = (one) => ({ id: one.id, kind, filename: one.filename });
  const data = JSON.stringify(plain(item));
  event.dataTransfer.setData(DRAG_TYPE, data);
  event.dataTransfer.setData(DRAG_ALL, JSON.stringify((all?.length ? all : [item]).map(plain)));
  event.dataTransfer.setData(dragKind(kind), "1");
  // The same item for drop targets that read the plain JSON form.
  event.dataTransfer.setData("application/json", data);
  event.dataTransfer.effectAllowed = "copy";
};

/** True while a library item is being dragged over (its content is readable only on the drop). */
export const carriesLibraryItem = (event) => Array.from(event?.dataTransfer?.types || []).includes(DRAG_TYPE);

/** Whether what is being dragged is a sound alone, from the library or the computer. */
export const carriesOnlySound = (event) => {
  const types = Array.from(event?.dataTransfer?.types || []);
  if (types.includes(DRAG_TYPE)) return types.includes(dragKind("audio"));
  const files = Array.from(event?.dataTransfer?.items || []).filter((entry) => entry.kind === "file");
  return files.length > 0 && files.every((entry) => (entry.type || "").startsWith("audio/"));
};

/** Every library item a drop carries, in order. */
export const droppedLibraryItems = (event) => {
  try {
    const all = JSON.parse(event.dataTransfer.getData(DRAG_ALL) || "null");
    if (Array.isArray(all) && all.length) return all.filter((item) => item && item.id != null && KINDS.includes(item.kind));
  } catch {
    // The single item below is what is left.
  }
  const one = droppedLibraryItem(event);
  return one ? [one] : [];
};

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

// showKind: { kind, at } opens that kind's list each time `at` changes.
const LibraryCard = ({ library, onPick, note, hint, showKind }) => {
  const { t } = useUiTranslation();
  const [kind, setKind] = useState("video");
  const { lists, query, setQuery, loading, loadingMore, error, more } = library;
  const shown = lists[kind];
  const [chosen, setChosen] = useState([]); // ids of the tiles picked with Ctrl or Shift
  const anchor = useRef(null);
  useEffect(() => { setChosen([]); anchor.current = null; }, [kind]);

  // `order`: the ids as the panel shows them, for the stretch between two Shift-clicks.
  const click = (item, itemKind, event, order = []) => {
    if (event?.shiftKey && anchor.current != null && order.includes(anchor.current)) {
      const [a, b] = [order.indexOf(anchor.current), order.indexOf(item.id)].sort((x, y) => x - y);
      setChosen(order.slice(a, b + 1));
      return;
    }
    if (event?.ctrlKey || event?.metaKey || event?.shiftKey) {
      anchor.current = item.id;
      setChosen((ids) => (ids.includes(item.id) ? ids.filter((id) => id !== item.id) : [...ids, item.id]));
      return;
    }
    setChosen([]);
    anchor.current = item.id;
    onPick(item, itemKind);
  };
  const drag = (event, item, itemKind) => {
    const together = chosen.includes(item.id)
      ? chosen.map((id) => lists[itemKind].items.find((one) => one.id === id)).filter(Boolean) : [item];
    startLibraryDrag(event, item, itemKind, together);
  };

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
        {chosen.length > 1 ? t("videoEditor.tools.library.chosen", { count: chosen.length }) : note || hint}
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
      onItemDragStart={drag}
      selectedIds={chosen}
      showKind={showKind}
      flat={Boolean(query.trim())}
      videos={lists.video.items}
      audios={lists.audio.items}
      images={lists.image.items}
      totals={{ video: lists.video.total, audio: lists.audio.total, image: lists.image.total }}
      loading={loading}
      onItemClick={click}
      onKindChange={setKind}
      toolbar={toolbar}
      footer={footer}
    />
    </Box>
  );
};

export default LibraryCard;
