// Search across pages, settings, files, media and memories. Mounted once in
// App; the search icon in the menus and Ctrl/Cmd+K open it through
// useGlobalSearchStore. Pages and settings answer as you type; files, media
// and memories are local API calls made once typing pauses, and a slow or
// failed one never holds up the rest.
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  Box,
  Dialog,
  InputAdornment,
  ListItemButton,
  TextField,
  Typography,
} from "@mui/material";
import SearchIcon from "@mui/icons-material/Search";
import { useUiTranslation } from "../../i18n";
import { useAppStore } from "../../stores/useAppStore";
import { hasStudio } from "../../config/profile";
import { NAV_CHROME } from "../../config/navCatalog";
import {
  SEARCH_GROUPS,
  searchFiles,
  searchMemories,
  searchPages,
  searchSettings,
  useGlobalSearchStore,
  visibleSearchCatalog,
} from "./searchSources";

export const SEARCH_DEBOUNCE_MS = 250;
// Shorter queries match nearly every file; pages and settings still answer.
const MIN_REMOTE_LENGTH = 2;
const MAX_PAGES = 8;
const MAX_SETTINGS = 6;

const REMOTE_SOURCES = [
  ["files", (q) => searchFiles(q)],
  ["media", (q) => searchFiles(q, { mediaOnly: true })],
  ["memories", (q) => searchMemories(q)],
];
const IDLE = { status: "idle", hits: [] };
const NO_REMOTE = Object.freeze({ files: IDLE, media: IDLE, memories: IDLE });
const SEARCHING = { status: "loading", hits: [] };
const ALL_SEARCHING = Object.freeze({ files: SEARCHING, media: SEARCHING, memories: SEARCHING });

const LIST_ID = "global-search-results";
const optionId = (index) => `global-search-option-${index}`;

const GlobalSearchDialog = () => {
  const { t } = useUiTranslation();
  const navigate = useNavigate();
  const open = useGlobalSearchStore((state) => state.open);
  const closeSearch = useGlobalSearchStore((state) => state.closeSearch);
  const focusRequest = useGlobalSearchStore((state) => state.focusRequest);
  const profile = useAppStore((state) => state.profile);
  const navChrome = useAppStore((state) => state.navChrome) || NAV_CHROME.SOFTWARE;
  const catalog = useMemo(() => visibleSearchCatalog(profile, navChrome), [profile, navChrome]);

  const [text, setText] = useState("");
  const [remote, setRemote] = useState(NO_REMOTE);
  const [active, setActive] = useState(0);
  // Each query gets a number; an answer for an older one is dropped, so a slow
  // reply for "ups" never replaces the one for "upscale".
  const requestRef = useRef(0);
  const listRef = useRef(null);
  const fieldRef = useRef(null);

  // The dialog's focus trap can take focus for its own container after the
  // field's autoFocus, so the field is focused again once the dialog has
  // opened, with the cursor after anything already typed. Only a request made
  // while the dialog was already open selects the query, to type over it.
  const focusField = useCallback((select = false) => {
    const field = fieldRef.current;
    if (!field) return;
    if (select) {
      field.focus();
      field.select();
      return;
    }
    if (document.activeElement === field) return;
    field.focus();
    const end = field.value.length;
    field.setSelectionRange?.(end, end);
  }, []);
  const handleEntered = useCallback(() => focusField(false), [focusField]);

  const wasOpenRef = useRef(false);
  const seenRequestRef = useRef(focusRequest);
  useEffect(() => {
    const reopened = open && wasOpenRef.current && focusRequest !== seenRequestRef.current;
    wasOpenRef.current = open;
    seenRequestRef.current = focusRequest;
    if (open) focusField(reopened);
  }, [focusRequest, open, focusField]);

  const query = text.trim();

  useEffect(() => {
    setActive(0);
    const request = ++requestRef.current;
    if (!open || query.length < MIN_REMOTE_LENGTH) {
      setRemote(NO_REMOTE);
      return undefined;
    }
    setRemote(ALL_SEARCHING);
    const timer = setTimeout(() => {
      for (const [group, run] of REMOTE_SOURCES) {
        Promise.resolve()
          .then(() => run(query))
          .then(
            (hits) => ({ status: "done", hits: hits || [] }),
            () => ({ status: "failed", hits: [] }),
          )
          .then((result) => {
            if (requestRef.current !== request) return;
            setRemote((prev) => ({ ...prev, [group]: result }));
          });
      }
    }, SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [open, query]);

  const groups = useMemo(() => {
    const local = {
      pages: query ? { status: "done", hits: searchPages(query, catalog).slice(0, MAX_PAGES) } : IDLE,
      settings: query ? { status: "done", hits: searchSettings(query, hasStudio(profile)).slice(0, MAX_SETTINGS) } : IDLE,
    };
    // `start` is the group's first row in the flat order the arrow keys walk.
    let start = 0;
    return SEARCH_GROUPS.map((group) => {
      const entry = { group, ...(local[group] || remote[group] || IDLE), start };
      start += entry.hits.length;
      return entry;
    });
  }, [query, catalog, remote]);

  const flat = useMemo(() => groups.flatMap((entry) => entry.hits), [groups]);
  const activeIndex = flat.length ? Math.min(active, flat.length - 1) : -1;

  useEffect(() => {
    if (activeIndex < 0) return;
    listRef.current?.querySelector(`#${optionId(activeIndex)}`)?.scrollIntoView?.({ block: "nearest" });
  }, [activeIndex]);

  // The query goes when the dialog closes, so the next open starts empty.
  const close = () => {
    setText("");
    closeSearch();
  };

  const openHit = (hit) => {
    if (!hit) return;
    close();
    navigate(hit.to);
  };

  const handleKeyDown = (event) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!flat.length) return;
      const step = event.key === "ArrowDown" ? 1 : -1;
      setActive((activeIndex + step + flat.length) % flat.length);
    } else if (event.key === "Enter") {
      event.preventDefault();
      openHit(flat[activeIndex]);
    }
  };

  const anything = groups.some((entry) => entry.hits.length > 0 || entry.status === "loading");

  return (
    <Dialog
      open={open}
      onClose={close}
      fullWidth
      maxWidth="sm"
      slotProps={{
        paper: { "aria-label": t("search.dialogLabel"), sx: { alignSelf: "flex-start", mt: "10vh" } },
        transition: { onEntered: handleEntered },
      }}
    >
      <Box sx={{ p: 1.5, borderBottom: 1, borderColor: "divider" }}>
        <TextField
          autoFocus
          inputRef={fieldRef}
          fullWidth
          size="small"
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={t("search.placeholder")}
          slotProps={{
            input: {
              startAdornment: (
                <InputAdornment position="start">
                  <SearchIcon fontSize="small" />
                </InputAdornment>
              ),
            },
            htmlInput: {
              "aria-label": t("search.fieldLabel"),
              role: "combobox",
              "aria-expanded": flat.length > 0,
              "aria-controls": LIST_ID,
              "aria-activedescendant": activeIndex >= 0 ? optionId(activeIndex) : undefined,
              autoComplete: "off",
              spellCheck: false,
            },
          }}
        />
      </Box>

      {/* Only options and their group labels sit in the listbox; the hint and
          each group's state (searching, unavailable) are plain text beside it. */}
      <Box sx={{ maxHeight: "60vh", overflowY: "auto", py: 0.5 }}>
        {!query && (
          <Typography variant="body2" sx={{ color: "text.secondary", px: 2, py: 1.5 }}>
            {t("search.hint")}
          </Typography>
        )}
        <Box id={LIST_ID} ref={listRef} role="listbox" aria-label={t("search.resultsLabel")}>
          {groups.map(({ group, hits, start }) => {
            if (hits.length === 0) return null;
            const headingId = `global-search-group-${group}`;
            return (
              <Box key={group} role="group" aria-labelledby={headingId} sx={{ pb: 0.5 }}>
                <Typography
                  id={headingId}
                  variant="caption"
                  component="div"
                  sx={{ px: 2, pt: 1, pb: 0.25, color: "text.secondary", fontWeight: 600, textTransform: "uppercase", letterSpacing: "0.06em" }}
                >
                  {t(`search.groups.${group}`)}
                </Typography>
                {hits.map((hit, offset) => {
                  const position = start + offset;
                  const selected = position === activeIndex;
                  return (
                    <ListItemButton
                      key={hit.id}
                      id={optionId(position)}
                      role="option"
                      aria-selected={selected}
                      selected={selected}
                      onMouseMove={() => {
                        if (!selected) setActive(position);
                      }}
                      onClick={() => openHit(hit)}
                      sx={{ px: 2, py: 0.5, display: "block" }}
                    >
                      <Typography variant="body2" noWrap>
                        {hit.label}
                      </Typography>
                      {hit.sublabel && (
                        <Typography variant="caption" noWrap component="div" sx={{ color: "text.secondary" }}>
                          {hit.sublabel}
                        </Typography>
                      )}
                    </ListItemButton>
                  );
                })}
              </Box>
            );
          })}
        </Box>
        <Box role="status" aria-live="polite">
          {query && !anything && groups.every((entry) => entry.status !== "failed") && (
            <Typography variant="body2" sx={{ color: "text.secondary", px: 2, py: 1.5 }}>
              {t("search.noResults")}
            </Typography>
          )}
          {groups.map(({ group, status }) => {
            if (status !== "loading" && status !== "failed") return null;
            return (
              <Typography key={group} variant="body2" sx={{ color: "text.secondary", px: 2, py: 0.5 }}>
                {t(status === "loading" ? `search.searchingGroup.${group}` : `search.unavailable.${group}`)}
              </Typography>
            );
          })}
        </Box>
      </Box>
    </Dialog>
  );
};

export default GlobalSearchDialog;
