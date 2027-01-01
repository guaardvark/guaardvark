// A page made of cards: each part of the page is a card on the shared board,
// in the shared card frame. The page hands over its parts and where each goes
// by default; the workspace keeps the arrangement (places, sizes, minimized
// cards, colours) in the backend's page-state store under `boardKey`.

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import PropTypes from "prop-types";
import { Badge, Button, useTheme } from "@mui/material";
import ViewQuiltIcon from "@mui/icons-material/ViewQuilt";
import CardBoard, { TILED } from "./CardBoard";

// The Dashboard's gaps between cards and around the board; the bar slot stays
// TILED's, which fits the card frame's title bar.
const SPACING = { marginScale: 1, paddingScale: 1, barPx: TILED.barPx };
import { barRows, fitRows, keepUntouched, layoutBottom, narrowReflow, repackRows } from "./boardGeometry";
import { loadBoardState, saveBoardState } from "./boardState";
import { CardFrameContext, useCardTabs } from "./useCardTabs";
import { layoutShortcutLabel, useLayoutShortcuts } from "./useLayoutShortcuts";
import TextInputDialog from "../common/TextInputDialog";
import { useAvailableHeight, useBoardGestures, useCardStacking, useMeasuredWidth } from "./useBoard";
import DashboardCardWrapper from "../dashboard/DashboardCardWrapper";
import EntityContextMenu from "../common/EntityContextMenu";
import useContextMenu from "../../hooks/useContextMenu";
import { useLayout, useDashboardWidth } from "../../contexts/LayoutContext";
import { usePageHeaderSlot } from "../layout/pageHeaderSlot";
import { useUiTranslation } from "../../i18n";

// A workspace card holds forms and galleries. Once the narrowest card of the
// arrangement would be under NARROW_CARD_PX the cards are stacked instead, in
// columns at least STACKED_CARD_PX wide.
const NARROW_CARD_PX = 360;
const STACKED_CARD_PX = 420;
// The arrangement is fitted to the screen while its shortest card keeps this
// much height (a title bar and as much again for content); below that the
// board scrolls at the grid's own row height instead.
const MIN_FITTED_CARD_PX = 96;

/**
 * The arrangement to show for a saved one: saved cards keep their place and
 * size (never under the card's least size), cards the page no longer has are dropped, and cards the save predates
 * take their default place. A save from another `version` is not used.
 */
export function workspaceLayout(defaults, saved, version) {
  if (!saved || saved.version !== version || !Array.isArray(saved.layout) || !saved.layout.length) return defaults;
  const defaultById = new Map(defaults.map((item) => [item.i, item]));
  const kept = saved.layout
    .filter((item) => defaultById.has(item.i))
    .map((item) => {
      const base = defaultById.get(item.i);
      // A save from before a card had a least size is brought up to it.
      return { ...base, x: item.x, y: item.y, w: Math.max(item.w, base.minW || 0), h: Math.max(item.h, base.minH || 0) };
    });
  const keptIds = new Set(kept.map((item) => item.i));
  return [...kept, ...defaults.filter((item) => !keptIds.has(item.i))];
}

/**
 * A preset's places stretched or squeezed in height so the arrangement ends on
 * the board's last row, whatever height it was drawn at.
 */
export function fitPresetToRows(places, rows) {
  const bottom = layoutBottom(Object.values(places));
  if (!rows || !bottom || bottom === rows) return places;
  const k = rows / bottom;
  return Object.fromEntries(
    Object.entries(places).map(([id, at]) => {
      const y = Math.round(at.y * k);
      return [id, { ...at, y, h: Math.max(1, Math.round((at.y + at.h) * k) - y) }];
    }),
  );
}

/**
 * Arrangements any board can offer when the page names none: every card at
 * full width one under another, and equal tiles, both inside `rows` rows (the
 * board's height) when given.
 */
export function standardPresets(defaults, columns, t, rows) {
  if (defaults.length < 2) return [];
  const ordered = [...defaults].sort((a, b) => a.y - b.y || a.x - b.x);
  const stacked = {};
  const total = ordered.reduce((sum, item) => sum + item.h, 0);
  const scale = rows && total > rows ? rows / total : 1;
  let y = 0;
  ordered.forEach((item, idx) => {
    const h = idx === ordered.length - 1 && scale < 1 ? rows - y : Math.max(1, Math.floor(item.h * scale));
    stacked[item.i] = { x: 0, y, w: columns, h };
    y += h;
  });
  const perRow = ordered.length <= 4 ? 2 : 3;
  const w = Math.floor(columns / perRow);
  const tileRows = Math.ceil(ordered.length / perRow);
  const tileH = rows ? Math.min(45, Math.floor(rows / tileRows)) : 45;
  const tiles = {};
  ordered.forEach((item, idx) => {
    tiles[item.i] = { x: (idx % perRow) * w, y: Math.floor(idx / perRow) * tileH, w, h: tileH };
  });
  return [
    { id: "tiles", label: t("layout.board.layouts.tiles"), layout: tiles },
    { id: "stacked", label: t("layout.board.layouts.stacked"), layout: stacked },
  ];
}

/**
 * @param {string} boardKey  names the saved arrangement (/api/state/board/<boardKey>): a-z, 0-9 and hyphens
 * @param {number} version   bump when the default layout changes shape, so everyone gets it once
 * @param {Array<{id: string, title: string, body: node, layout: {x, y, w, h, minW?, minH?}}>} cards
 * @param {Array<{id: string, label: string, layout: Object<string, {x, y, w, h}>}>} [presets]
 *   ready-made arrangements offered in the board's menus; `layout` maps a card id to its place.
 *   A page that names none gets the standard ones.
 * @param {number} [rows]  the board's height in rows when that is more than the default arrangement
 *   uses: the cards stay small and the rows under them are free to move cards into
 * @param {Object<string, string[]>} [defaultTabGroups]  cards that start behind another card's tabs:
 *   a host card's id mapped to the ids shown as tabs after its own. The person's own grouping,
 *   once saved under this `version`, is used instead.
 * @param {number} [minCardPx]  for a page of small cards: the narrowest a card may get before the
 *   cards are stacked, and the least width of a stacked column, instead of the widths a form needs
 * @param {number} [narrowAtPx]  for a page with one narrow card (a tool strip) among wide ones: the
 *   width that card may shrink to before the cards are stacked; stacked columns keep their width
 * @param {{ids: string[], at: *, unhide?: boolean}} [bring]  cards to bring forward from behind another
 *   card's tab each time `at` changes; with `unhide`, a hidden or minimized one is opened as well
 */
const CardWorkspace = ({ boardKey, version = 1, cards, presets, rows: minRows = 0, minCardPx, narrowAtPx, defaultTabGroups, bring }) => {
  const { t } = useUiTranslation();
  const { gridSettings } = useLayout();
  const cardInset = useTheme().board?.cardInset ?? 0;
  const { COLS_COUNT, CARD_MARGIN_PX, CONTAINER_PADDING_PX } = gridSettings;
  const [containerRef, width] = useMeasuredWidth(useDashboardWidth());
  const [boardNode, setBoardNode] = useState(null);
  const attachBoard = useCallback(
    (el) => {
      containerRef(el);
      setBoardNode(el);
    },
    [containerRef],
  );
  const availHeight = useAvailableHeight(boardNode);
  const headerSlot = usePageHeaderSlot();

  // Card ids and default places only change when the page changes its cards.
  const defaultsKey = JSON.stringify(cards.map((card) => [card.id, card.layout]));
  const defaults = useMemo(
    () => cards.map((card) => ({ minW: 20, minH: 10, ...card.layout, i: card.id })),
    [defaultsKey],
  );
  // The board is as many rows as the default arrangement, and those rows fill
  // the screen: every card is on screen, overlapped or minimized if need be.
  const boardRows = useMemo(() => Math.max(layoutBottom(defaults), minRows), [defaults, minRows]);

  const [layout, setLayout] = useState(defaults);
  const [minimized, setMinimized] = useState({});
  const [colors, setColors] = useState({});
  const [hidden, setHidden] = useState({});
  // Arrangements the person saved under a name: places, minimized, hidden and tabbed cards.
  const [savedLayouts, setSavedLayouts] = useState([]);
  const [namingLayout, setNamingLayout] = useState(false);
  const savedLayoutsRef = useRef(savedLayouts);
  savedLayoutsRef.current = savedLayouts;
  const loaded = useRef(false);
  const stacking = useCardStacking();
  const menu = useContextMenu();

  const layoutRef = useRef(layout);
  layoutRef.current = layout;
  const minimizedRef = useRef(minimized);
  minimizedRef.current = minimized;
  const colorsRef = useRef(colors);
  colorsRef.current = colors;
  const hiddenRef = useRef(hidden);
  hiddenRef.current = hidden;
  const tabGroupsRef = useRef({});
  // The save below, for the tab changes made before it is defined.
  const saveRef = useRef(() => {});
  const cardTabs = useCardTabs(
    cards.map((card) => card.id),
    (id) => cards.find((card) => card.id === id)?.title || id,
    (tabGroups) => saveRef.current({ tabGroups }),
  );
  tabGroupsRef.current = cardTabs.groups;
  const loadTabs = cardTabs.load;
  const defaultTabsKey = JSON.stringify(defaultTabGroups || {});
  const defaultTabs = useMemo(() => JSON.parse(defaultTabsKey), [defaultTabsKey]);
  const gestures = useBoardGestures(
    useCallback(() => layoutRef.current, []),
    useCallback(() => minimizedRef.current, []),
  );

  useEffect(() => {
    let cancelled = false;
    loadBoardState(`board/${boardKey}`)
      .then((saved) => {
        if (cancelled) return;
        setLayout(workspaceLayout(defaults, saved, version));
        // Colours belong to a card, not to an arrangement, so they outlive a new version.
        if (saved?.cardColors) setColors(saved.cardColors);
        // Like colours, which cards share a card is the person's, whatever the arrangement.
        // A save from another version predates the cards the page starts tabbed, so those start tabbed.
        if (saved?.version === version && saved.tabGroups) loadTabs(saved.tabGroups);
        else loadTabs({ ...defaultTabs, ...(saved?.tabGroups || {}) });
        // Saved layouts name their cards, so they outlive a new version too.
        if (Array.isArray(saved?.savedLayouts)) setSavedLayouts(saved.savedLayouts);
        if (saved?.version === version) {
          if (saved.minimizedCards) setMinimized(saved.minimizedCards);
          if (saved.hiddenCards) setHidden(saved.hiddenCards);
        }
      })
      // An arrangement that cannot be read is not worth stopping the page for.
      .catch(() => {})
      .finally(() => {
        if (!cancelled) loaded.current = true;
      });
    return () => {
      cancelled = true;
    };
  }, [boardKey, version, defaults, loadTabs, defaultTabs]);

  const save = useCallback(
    (next = {}) => {
      // Nothing is written until the saved arrangement has been read.
      if (!loaded.current) return;
      saveBoardState(`board/${boardKey}`, {
        version,
        // Saved in the order the cards are stacked, so they are drawn that way again.
        layout: stacking.inOrder(next.layout ?? layoutRef.current),
        cardColors: next.colors ?? colorsRef.current,
        minimizedCards: next.minimized ?? minimizedRef.current,
        hiddenCards: next.hidden ?? hiddenRef.current,
        tabGroups: next.tabGroups ?? tabGroupsRef.current,
        savedLayouts: next.savedLayouts ?? savedLayoutsRef.current,
        lastSaved: new Date().toISOString(),
      }).catch((err) => console.warn(`${boardKey}: arrangement not saved:`, err));
    },
    [boardKey, version, stacking],
  );
  saveRef.current = save;

  // On a narrow page the cards are shown stacked at a readable width instead of
  // shrinking; that view is derived and nothing done in it is kept.
  const narrowest = Math.min(...defaults.map((item) => item.w));
  const reflow = {
    isNarrow: narrowReflow(gridSettings, width, narrowest, narrowAtPx || minCardPx || NARROW_CARD_PX).isNarrow,
    cardsPerRow: narrowReflow(gridSettings, width, narrowest, minCardPx || STACKED_CARD_PX).cardsPerRow,
  };
  const margin = CARD_MARGIN_PX * SPACING.marginScale;
  const padding = CONTAINER_PADDING_PX * SPACING.paddingScale;
  const barPx = SPACING.barPx + 2 * cardInset;
  // The shortest card is taken from the page's own arrangement, so resizing
  // one card small never tips the whole board into scrolling.
  const shortestRows = Math.min(...defaults.map((item) => item.h));
  const wideFit = fitRows(availHeight, boardRows, padding, margin, MIN_FITTED_CARD_PX / shortestRows);
  const wideBarRows = barRows(wideFit?.rowHeight ?? gridSettings.ROW_HEIGHT_PX, wideFit?.marginY ?? margin, barPx);
  const shown = useMemo(() => {
    const visible = layout.filter((item) => !hidden[item.i] && !cardTabs.tabbed.has(item.i));
    // A card stays where it was put, below the screen or past its right edge
    // included; the board grows and scrolls to it.
    if (!reflow.isNarrow) return visible;
    // A minimized card keeps a bar's worth of rows. The board draws that bar
    // in the rows it is fitted to, which are shorter than the grid's own, so
    // the count is taken again from the fitted rows until the two agree;
    // otherwise the bar is drawn taller than its slot and covers the next card.
    const packed = (rows) =>
      repackRows(
        visible.map((item) => (minimized[item.i] ? { ...item, h: rows } : item)),
        COLS_COUNT,
        reflow.cardsPerRow,
        40,
      );
    let rows = barRows(gridSettings.ROW_HEIGHT_PX, margin, barPx);
    let out = packed(rows);
    for (let pass = 0; pass < 4; pass += 1) {
      const fit = fitRows(availHeight, layoutBottom(out), padding, margin);
      const fitted = fit ? barRows(fit.rowHeight, fit.marginY, barPx) : rows;
      if (fitted <= rows) break;
      rows = fitted;
      out = packed(rows);
    }
    return out;
  }, [reflow.isNarrow, reflow.cardsPerRow, layout, hidden, cardTabs.tabbed, minimized, boardRows, wideBarRows, gridSettings.ROW_HEIGHT_PX, margin, padding, barPx, availHeight, COLS_COUNT]);
  const shownRef = useRef(shown);
  shownRef.current = shown;
  // The stacked view fits too, when its rows would still be usable.
  const boardFit = reflow.isNarrow ? fitRows(availHeight, layoutBottom(shown), padding, margin) : wideFit;
  const fittedGrid = useMemo(
    () => (boardFit ? { ...gridSettings, ROW_HEIGHT_PX: boardFit.rowHeight } : gridSettings),
    [gridSettings, boardFit?.rowHeight],
  );
  const spacing = useMemo(
    () => (boardFit ? { ...SPACING, marginY: boardFit.marginY } : SPACING),
    [boardFit?.marginY],
  );

  const onUserLayoutChange = (reported, fromDrag) => {
    if (reflow.isNarrow) return;
    const settled = gestures.settle(reported, fromDrag);
    if (!settled) return;
    // The board only reports the cards it shows; hidden ones keep their place.
    const reportedIds = new Set(settled.map((item) => item.i));
    const merged = [...settled, ...layoutRef.current.filter((item) => !reportedIds.has(item.i))];
    const next = keepUntouched(merged, shownRef.current, layoutRef.current);
    // A press on a bar that moved nothing is not a change to keep.
    if (next === layoutRef.current) return;
    setLayout(next);
    save({ layout: next });
  };

  const toggleMinimize = (cardId) => {
    gestures.beginToggle(cardId);
    const next = { ...minimizedRef.current, [cardId]: !minimizedRef.current[cardId] };
    setMinimized(next);
    save({ minimized: next });
  };

  const changeColor = (cardId, color) => {
    const next = { ...colorsRef.current, [cardId]: color };
    if (!color) delete next[cardId];
    setColors(next);
    save({ colors: next });
  };

  const resetLayout = () => {
    setLayout(defaults);
    setMinimized({});
    setColors({});
    setHidden({});
    cardTabs.load(defaultTabs);
    stacking.reset();
    save({ layout: defaults, minimized: {}, colors: {}, hidden: {}, tabGroups: defaultTabs });
  };

  // A ready-made arrangement: every card shown and open, each in the preset's place.
  const applyPreset = (preset) => {
    const placed = fitPresetToRows(preset.layout, boardRows);
    const next = defaults.map((item) => ({ ...item, ...(placed[item.i] || {}) }));
    setLayout(next);
    setMinimized({});
    setHidden({});
    stacking.reset();
    save({ layout: next, minimized: {}, hidden: {} });
  };

  const known = new Set(defaults.map((item) => item.i));
  const onlyKnown = (map) => Object.fromEntries(Object.entries(map || {}).filter(([id]) => known.has(id)));

  const saveCurrentLayout = (label) => {
    const entry = {
      id: `saved-${Date.now()}`,
      label,
      layout: Object.fromEntries(layoutRef.current.map(({ i, x, y, w, h }) => [i, { x, y, w, h }])),
      minimized: minimizedRef.current,
      hidden: hiddenRef.current,
      tabGroups: tabGroupsRef.current,
    };
    const next = [...savedLayoutsRef.current, entry];
    setSavedLayouts(next);
    save({ savedLayouts: next });
  };

  // A saved layout as it was, for the cards the page still has.
  const applySavedLayout = (entry) => {
    const next = defaults.map((item) => ({ ...item, ...(entry.layout?.[item.i] || {}) }));
    const nextMinimized = onlyKnown(entry.minimized);
    const nextHidden = onlyKnown(entry.hidden);
    setLayout(next);
    setMinimized(nextMinimized);
    setHidden(nextHidden);
    cardTabs.load(entry.tabGroups || {});
    tabGroupsRef.current = entry.tabGroups || {};
    stacking.reset();
    save({ layout: next, minimized: nextMinimized, hidden: nextHidden, tabGroups: tabGroupsRef.current });
  };

  const removeSavedLayout = (id) => {
    const next = savedLayoutsRef.current.filter((entry) => entry.id !== id);
    setSavedLayouts(next);
    save({ savedLayouts: next });
  };

  const hideCard = (cardId) => {
    const next = { ...hiddenRef.current, [cardId]: true };
    setHidden(next);
    save({ hidden: next });
  };

  const showCards = (cardIds) => {
    const next = { ...hiddenRef.current };
    cardIds.forEach((id) => delete next[id]);
    setHidden(next);
    save({ hidden: next });
  };

  const bringNow = useRef(null);
  bringNow.current = () => {
    cardTabs.bring(bring.ids);
    if (!bring.unhide) return;
    const shut = [...new Set(bring.ids.flatMap((id) => [id, cardTabs.hostOf(id)]))];
    if (shut.some((id) => hiddenRef.current[id])) showCards(shut);
    shut.filter((id) => minimizedRef.current[id]).forEach(toggleMinimize);
  };
  useEffect(() => {
    if (bring) bringNow.current();
  }, [bring?.at]);

  const byId = new Map(cards.map((card) => [card.id, card]));
  const hiddenIds = cards.map((card) => card.id).filter((id) => hidden[id]);

  // The same items on a card's bar and on the empty board: tiled cards can leave no board to right-click.
  const offered = presets || standardPresets(defaults, COLS_COUNT, t, boardRows);
  // Every layout the page offers, in menu order; the first nine have shortcuts.
  const layoutChoices = [
    ...offered.map((preset) => ({ label: preset.label, apply: () => applyPreset(preset) })),
    ...savedLayouts.map((entry) => ({ label: entry.label, apply: () => applySavedLayout(entry) })),
  ];
  useLayoutShortcuts(layoutChoices.map((choice) => choice.apply));
  const boardActions = () => [
    ...layoutChoices.map((choice, idx) => ({
      label: t("layout.board.useLayout", { name: choice.label }),
      hint: layoutShortcutLabel(idx),
      onClick: choice.apply,
      dividerBefore: idx === offered.length && idx > 0,
    })),
    { label: t("layout.board.saveLayout"), onClick: () => setNamingLayout(true), dividerBefore: true },
    savedLayouts.length > 0 && {
      label: t("layout.board.removeSavedLayout"),
      children: savedLayouts.map((entry) => ({ label: entry.label, onClick: () => removeSavedLayout(entry.id) })),
    },
    { label: t("layout.board.resetLayout"), onClick: resetLayout },
    ...hiddenIds.map((id, idx) => ({
      label: t("dashboard.menu.showCard", { card: byId.get(id).title }),
      onClick: () => showCards([id]),
      dividerBefore: idx === 0,
    })),
    hiddenIds.length > 1 && { label: t("dashboard.menu.showAllHidden"), onClick: () => showCards(hiddenIds) },
  ].filter(Boolean);

  return (
    <div
      onContextMenu={(e) => {
        // The empty board only; a card has menus of its own.
        if (!e.target.closest?.("[data-card-id]")) menu.open(e);
      }}
    >
      <CardBoard
        containerRef={attachBoard}
        width={width}
        grid={fittedGrid}
        spacing={spacing}
        layout={shown}
        minimized={minimized}
        stacking={stacking}
        locked={reflow.isNarrow}
        dragHandle=".card-header-buttons"
        onDragStart={gestures.onDragStart}
        onDragStop={(reported) => onUserLayoutChange(reported, true)}
        onResizeStop={(reported) => onUserLayoutChange(reported, false)}
        renderCard={(item, isMinimized) => {
          const card = byId.get(item.i);
          const onBoard = shown.map((placed) => placed.i);
          return (
            <CardFrameContext.Provider value={cardTabs.frameFor(item.i, onBoard, (id) => byId.get(id)?.body)}>
            <DashboardCardWrapper
              id={`${boardKey}-${item.i}`}
              title={card.title}
              cardColor={colors[item.i]}
              onCardColorChange={(color) => changeColor(item.i, color)}
              isMinimized={isMinimized}
              onToggleMinimize={() => toggleMinimize(item.i)}
              keepMounted
              onHideCard={() => hideCard(item.i)}
              minHeightPx={0}
              contextMenuArea="header"
              contextMenuActions={boardActions()}
            >
              {card.body}
            </DashboardCardWrapper>
            </CardFrameContext.Provider>
          );
        }}
      />
      {headerSlot &&
        createPortal(
          <Badge badgeContent={hiddenIds.length} color="primary" overlap="rectangular">
            <Button
              size="small"
              color="inherit"
              aria-haspopup="menu"
              startIcon={<ViewQuiltIcon fontSize="small" />}
              onClick={(e) => menu.open(e)}
              sx={{ textTransform: "none", opacity: 0.8, "&:hover": { opacity: 1 } }}
            >
              {t("layout.board.layout")}
            </Button>
          </Badge>,
          headerSlot,
        )}
      <TextInputDialog
        open={namingLayout}
        title={t("layout.board.saveLayoutTitle")}
        label={t("layout.board.layoutName")}
        initialValue={t("layout.board.defaultLayoutName", { n: savedLayouts.length + 1 })}
        submitLabel={t("layout.board.saveLayoutButton")}
        onSubmit={(name) => {
          setNamingLayout(false);
          saveCurrentLayout(name);
        }}
        onClose={() => setNamingLayout(false)}
      />
      <EntityContextMenu
        anchorPosition={menu.anchorPosition}
        onClose={menu.close}
        actions={menu.isOpen ? boardActions() : []}
      />
    </div>
  );
};

CardWorkspace.propTypes = {
  boardKey: PropTypes.string.isRequired,
  version: PropTypes.number,
  cards: PropTypes.arrayOf(
    PropTypes.shape({
      id: PropTypes.string.isRequired,
      title: PropTypes.string.isRequired,
      body: PropTypes.node,
      layout: PropTypes.object.isRequired,
    }),
  ).isRequired,
  rows: PropTypes.number,
  minCardPx: PropTypes.number,
  narrowAtPx: PropTypes.number,
  defaultTabGroups: PropTypes.objectOf(PropTypes.arrayOf(PropTypes.string)),
  bring: PropTypes.shape({ ids: PropTypes.arrayOf(PropTypes.string).isRequired, at: PropTypes.any, unhide: PropTypes.bool }),
  presets: PropTypes.arrayOf(
    PropTypes.shape({
      id: PropTypes.string.isRequired,
      label: PropTypes.string.isRequired,
      layout: PropTypes.object.isRequired,
    }),
  ),
};

export default CardWorkspace;
