// What VarkVid's cards share: the fields each layout edits, and how a shot or
// a length reads in one line.

// The text fields each layout shows on a shot. List fields hold one item per line.
export const LAYOUT_FIELDS = {
  title: [["heading", 70], ["kicker", 34]],
  statement: [["heading", 110]],
  stat: [["value", 12], ["label", 70], ["kicker", 34]],
  list: [["heading", 60], ["items", 58, true]],
  steps: [["heading", 60], ["items", 44, true]],
  compare: [["left_title", 22], ["right_title", 22], ["left_items", 40, true], ["right_items", 40, true]],
  quote: [["heading", 150], ["attribution", 50]],
  chart: [["heading", 60]],
  still: [["heading", 70]],
  clip: [["heading", 70]],
  closing: [["heading", 70], ["action", 46]],
};
// A chart's bars come only from the planner, so it is not offered as a layout to switch to.
export const LAYOUTS = Object.keys(LAYOUT_FIELDS).filter((name) => name !== "chart");
// Extra seconds a shot can be asked to stay up.
export const HOLDS = [0, 1, 2, 3, 5, 8];
export const MEDIA_LAYOUTS = new Set(["still", "clip"]);

export const minutes = (seconds) => {
  const whole = Math.round(seconds);
  return whole < 60 ? `${whole}s` : `${Math.floor(whole / 60)}m ${String(whole % 60).padStart(2, "0")}s`;
};

/** The words a shot puts on screen, as one line for its closed row. */
export const shotLine = (shot) => {
  if (shot.template === "stat") return [shot.value, shot.label].filter(Boolean).join(" · ");
  if (shot.template === "compare") return [shot.left_title, shot.right_title].filter(Boolean).join(" / ");
  return shot.heading || "";
};

/** A render stage in the page's language; the server's own words when it sends a stage this page has none for. */
export const stageText = (progress, t) => {
  if (!progress) return t("varkvid.rendering");
  const stage = progress.code
    ? t(`varkvid.stages.${progress.code}`, { defaultValue: progress.stage })
    : progress.stage || t("varkvid.rendering");
  if (!progress.shape || !(progress.count > 1)) return stage;
  return t("varkvid.stageOf", {
    shape: t(`varkvid.shapes.${progress.shape}`),
    position: progress.position,
    count: progress.count,
    stage,
  });
};
