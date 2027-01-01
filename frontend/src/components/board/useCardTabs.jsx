// What a board needs to let the person put cards behind each other's tabs:
// the groups, the menu items that change them, and the frame context each
// card on the board is drawn with (see DashboardCardWrapper).

import React, { createContext, useCallback, useContext, useMemo, useRef, useState } from "react";
import { hostOf, pruneGroups, tabInto, tabbedIds, untab } from "./tabGroups";
import { useUiTranslation } from "../../i18n";

/**
 * Read by the card frame. On the board: `tabs` (host first), `activeTab`,
 * `selectTab`, `tabActions(id)` for a tab's right-click menu, `panels` (the
 * other tabs' bodies) and `extraActions` for the card's own menu. Inside a tab:
 * `{ bare: true }`, and the frame draws its body alone.
 */
export const CardFrameContext = createContext(null);

export const useCardFrame = () => useContext(CardFrameContext);

/** A card's body shown inside another card's tab: its frame draws no bar of its own. */
export const BareCard = ({ children }) => (
  <CardFrameContext.Provider value={BARE}>{children}</CardFrameContext.Provider>
);
const BARE = { bare: true };

/**
 * @param {string[]} cardIds   every card the page has
 * @param {function} titleOf   (cardId) => the card's title
 * @param {function} onChange  (groups) => void, after the person changes them; the page saves them
 */
export function useCardTabs(cardIds, titleOf, onChange) {
  const { t } = useUiTranslation();
  const [groups, setGroupsState] = useState({});
  const [active, setActive] = useState({});
  const groupsRef = useRef(groups);
  groupsRef.current = groups;
  const idsKey = cardIds.join(",");

  const brought = useRef([]);
  const select = useCallback((cardId) => {
    const host = hostOf(groupsRef.current, cardId);
    setActive((prev) => (prev[host] === cardId ? prev : { ...prev, [host]: cardId }));
  }, []);
  /** Bring these cards' tabs forward; nothing to do for one that is not behind a tab. */
  const bring = useCallback((cardIds) => {
    brought.current = cardIds;
    cardIds.forEach(select);
  }, [select]);

  /** The groups a save held, checked against the cards the page has now. */
  const load = useCallback(
    (saved) => {
      const next = pruneGroups(saved, idsKey.split(","));
      groupsRef.current = next;
      setGroupsState(next);
      // A card brought forward before its group was known is in front of it now.
      brought.current.forEach(select);
    },
    [idsKey, select],
  );

  const change = useCallback(
    (next) => {
      setGroupsState(next);
      onChange?.(next);
    },
    [onChange],
  );

  const tabbed = useMemo(() => tabbedIds(groups), [groups]);

  /**
   * The frame context for a card on the board.
   * @param {string} cardId
   * @param {string[]} onBoard  the ids of the cards the person can see on the board
   * @param {function} renderBody  (cardId) => the body to show behind that card's tab
   */
  const frameFor = (cardId, onBoard, renderBody) => {
    const members = groups[cardId] || [];
    const others = onBoard.filter((id) => id !== cardId);
    const extraActions = others.length
      ? [
          {
            label: t("layout.board.tabs.addAsTab"),
            children: others.map((id) => ({
              label: titleOf(id),
              onClick: () => change(tabInto(groupsRef.current, cardId, id)),
            })),
          },
        ]
      : [];
    if (!members.length) return { extraActions };
    const ids = [cardId, ...members];
    const separateAll = {
      label: t("layout.board.tabs.separateAll"),
      onClick: () => {
        const next = { ...groupsRef.current };
        delete next[cardId];
        change(next);
      },
    };
    const current = ids.includes(active[cardId]) ? active[cardId] : cardId;
    return {
      tabs: ids.map((id) => ({ id, label: titleOf(id) })),
      activeTab: current,
      selectTab: (id) => setActive((prev) => ({ ...prev, [cardId]: id })),
      tabActions: (id) => [
        { label: t("layout.board.tabs.ownCard", { card: titleOf(id) }), onClick: () => change(untab(groupsRef.current, id)) },
        separateAll,
      ],
      panels: members.map((id) => ({
        id,
        body: <BareCard key={id}>{renderBody(id)}</BareCard>,
      })),
      extraActions: [...extraActions, separateAll],
    };
  };

  return { groups, tabbed, load, change, bring, frameFor, hostOf: (id) => hostOf(groups, id) };
}
