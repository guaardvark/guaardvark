// Cards the person has put behind the tabs of another card. A board keeps
// `groups`: each host card's id maps to the ids shown as tabs after its own,
// in tab order. A card in some host's list is not on the board itself; it
// keeps its own grid place for when it is moved back out.

/** The card whose tabs hold `cardId`, or `cardId` itself when it is on the board. */
export function hostOf(groups, cardId) {
  for (const [host, members] of Object.entries(groups || {})) {
    if (members.includes(cardId)) return host;
  }
  return cardId;
}

/** Every card that is behind another card's tab. */
export function tabbedIds(groups) {
  return new Set(Object.values(groups || {}).flat());
}

/**
 * `cardId` moved behind a tab of `targetId`'s card. Tabs the moving card
 * already held come along after it, so nothing ends up on the board unasked.
 */
export function tabInto(groups, cardId, targetId) {
  const host = hostOf(groups, targetId);
  if (host === hostOf(groups, cardId)) return groups;
  const moving = [cardId, ...(groups[cardId] || [])];
  const next = {};
  for (const [h, members] of Object.entries(groups)) {
    if (h === cardId) continue;
    const kept = members.filter((id) => !moving.includes(id));
    if (kept.length) next[h] = kept;
  }
  next[host] = [...(next[host] || []), ...moving];
  return next;
}

/**
 * `cardId` back on the board as a card of its own. When it was the host, the
 * first of its tabs takes the card over, holding the rest.
 */
export function untab(groups, cardId) {
  const next = {};
  for (const [h, members] of Object.entries(groups)) {
    if (h === cardId) {
      const [first, ...rest] = members;
      if (first && rest.length) next[first] = rest;
      continue;
    }
    const kept = members.filter((id) => id !== cardId);
    if (kept.length) next[h] = kept;
  }
  return next;
}

/**
 * Groups as saved, less any card the page no longer has, a card listed twice,
 * or a host left with no tabs.
 */
export function pruneGroups(saved, knownIds) {
  if (!saved || typeof saved !== "object") return {};
  const known = new Set(knownIds);
  const seen = new Set();
  const next = {};
  for (const [host, members] of Object.entries(saved)) {
    if (!known.has(host) || seen.has(host) || !Array.isArray(members)) continue;
    seen.add(host);
    const kept = members.filter((id) => known.has(id) && id !== host && !seen.has(id) && !saved[id]);
    kept.forEach((id) => seen.add(id));
    if (kept.length) next[host] = kept;
  }
  return next;
}
