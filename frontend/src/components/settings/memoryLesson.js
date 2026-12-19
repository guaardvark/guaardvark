// A lesson memory's content, shared by the Agent Memory list and global search.
import { translate } from "../../i18n";

// Parse a lesson's JSON content: a lesson_summary memory, or a type "lesson"
// row holding the same {title, steps} JSON (lessons shipped in a bundle).
// Returns null if the content isn't valid JSON — caller falls back to generic
// rendering so malformed lessons are still visible (and editable via the
// plain text dialog).
export const parseLesson = (memory) => {
  const isSummary = memory?.source === "lesson_summary";
  if (!isSummary && memory?.type !== "lesson") return null;
  try {
    const parsed = JSON.parse(memory.content);
    if (!parsed || typeof parsed !== "object") return null;
    if (!isSummary && !Array.isArray(parsed.steps)) return null;
    return {
      title: (parsed.title || translate("settingsMemory.untitledLesson")).toString(),
      stepCount: Array.isArray(parsed.steps) ? parsed.steps.length : 0,
      paramCount: Array.isArray(parsed.parameters) ? parsed.parameters.length : 0,
    };
  } catch {
    return null;
  }
};
