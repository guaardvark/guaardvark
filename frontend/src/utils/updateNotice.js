// frontend/src/utils/updateNotice.js
// Whether to say "Updated to X.Y.Z" once after the installed version went up.
// The last version this browser saw is kept in localStorage; nothing is sent.

export const SEEN_VERSION_KEY = "guaardvark.update.seenVersion";

const parse = (text) => {
  const match = /^(\d+)\.(\d+)\.(\d+)$/.exec(String(text || "").trim());
  return match ? match.slice(1).map(Number) : null;
};

/** True when `installed` is a newer X.Y.Z than `seen`. */
export const isNewer = (installed, seen) => {
  const a = parse(installed);
  const b = parse(seen);
  if (!a || !b) return false;
  for (let i = 0; i < 3; i += 1) {
    if (a[i] !== b[i]) return a[i] > b[i];
  }
  return false;
};

const read = (storage) => {
  try {
    return storage.getItem(SEEN_VERSION_KEY);
  } catch {
    return null;
  }
};

export const markVersionSeen = (version, storage = window.localStorage) => {
  try {
    storage.setItem(SEEN_VERSION_KEY, String(version));
  } catch {
    // Storage is blocked: the notice shows again next load, which is the safe side.
  }
};

/**
 * The version to announce, or null. A browser that has never seen a version
 * (a new install, a new browser) records the current one and announces
 * nothing: nothing was updated as far as this person can tell.
 */
export const versionToAnnounce = (installed, storage = window.localStorage) => {
  if (!parse(installed)) return null;
  const seen = read(storage);
  if (!seen) {
    markVersionSeen(installed, storage);
    return null;
  }
  if (isNewer(installed, seen)) return installed;
  // A rollback or a reinstall of an older version: follow it down quietly so
  // the next real update is announced.
  if (seen !== installed) markVersionSeen(installed, storage);
  return null;
};
