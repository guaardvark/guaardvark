// How a clip's lip-sync record (backend lip_sync_score) is put into words on
// the Music Video cut list and the Film Crew storyboard.
import { translate } from "../i18n";

/** Whether a record says the mouth is off the voice, so the clip can be rendered again for it. */
export const lipSyncOffVoice = (record) => record?.state === "offset" || record?.state === "low";

/**
 * The chip for one record: its label, MUI color and the tooltip with the
 * numbers behind it, or null when the clip has no record.
 * @param {object|null} record  {state, r, best_r, offset_s, correction_s, tries, checked, open_share}
 */
export function lipSyncChip(record) {
  if (!record || !record.state) return null;
  const offset = Math.abs(Number(record.offset_s) || 0).toFixed(2);
  const late = Number(record.offset_s) > 0;
  const numbers = translate("videoGenerator.lipSync.numbers", {
    r: record.r ?? "–",
    best: record.best_r ?? "–",
    offset,
    side: translate(late ? "videoGenerator.lipSync.late" : "videoGenerator.lipSync.early"),
    open: record.open_share != null ? Math.round(record.open_share * 100) : "–",
    tries: record.tries || 1,
  });
  const corrected = record.checked && record.correction_s != null && Number(record.correction_s) !== 0;
  switch (record.state) {
    case "not_scored":
      return { label: translate("videoGenerator.lipSync.notScored"), color: "default", tooltip: record.reason || "" };
    case "in_sync":
      return { label: translate("videoGenerator.lipSync.inSync"), color: "success", tooltip: numbers };
    case "correctable":
      return corrected
        ? { label: translate("videoGenerator.lipSync.corrected", { offset }), color: "success", tooltip: numbers }
        : { label: translate("videoGenerator.lipSync.off", { offset }), color: "warning", tooltip: numbers };
    case "offset":
      return { label: translate("videoGenerator.lipSync.off", { offset }), color: "warning", tooltip: numbers };
    case "no_face":
      return { label: translate("videoGenerator.lipSync.noFace"), color: "default", tooltip: numbers };
    default:
      return { label: translate("videoGenerator.lipSync.weak"), color: "warning", tooltip: numbers };
  }
}
