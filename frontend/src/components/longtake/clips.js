// Small helpers for a long take made clip by clip: one stored clip per picture.

const STATE_LABELS = {
  ready: "ready",
  making: "making",
  not_made: "notMade",
  out_of_date: "needsRemaking",
  failed: "failed",
  waiting_picture: "pictureNotMade",
  waiting_clip: "clipBeforeNotMade",
};

// A time in a song as m:ss.
export const songTime = (seconds) => {
  const total = Math.round(Number(seconds) || 0);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
};

// The label for a clip's state as the backend names it (long_shot.clip_state).
export const clipLabelKey = (state) => `longTake.clips.state.${STATE_LABELS[state] || "notMade"}`;

// How many clips "Make clips" would make now: those not made, out of date or failed.
export const makeCount = (take) => {
  const c = take?.clips;
  return c ? (c.to_make || 0) + (c.out_of_date || 0) + (c.failed || 0) : 0;
};

// A take's length as m:ss.
export const lengthText = (take) => {
  const total = Math.round(Number(take?.duration_s) || 0);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
};

// Whether a dry run says the change would send finished clips or pictures back.
export const needsConfirm = (preview) =>
  Boolean(preview && ((preview.clips_to_remake || []).length || (preview.pictures_to_remake || []).length));

export const sizeText = (bytes) => {
  const mb = (Number(bytes) || 0) / (1024 * 1024);
  return mb >= 1024 ? `${Math.round((mb / 1024) * 10) / 10} GB` : `${Math.round(mb)} MB`;
};
