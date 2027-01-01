// A ready clip of a take on its way to the Video Editor's timeline. The clip is
// named by its take and its row; the timeline asks for its library file on the drop.
const DRAG_TYPE = "application/x-guaardvark-take-clip";

/** Put clip `seg` of take `takeId` on a drag; false when it has no finished clip to give. */
export const startTakeClipDrag = (event, takeId, seg) => {
  if (!takeId || !seg?.id || !seg.url || seg.state !== "ready") return false;
  event.dataTransfer.setData(DRAG_TYPE, JSON.stringify({ take: takeId, clip: seg.id }));
  return true;
};

export const carriesTakeClip = (event) => Array.from(event?.dataTransfer?.types || []).includes(DRAG_TYPE);

/** { take, clip } of a dropped take clip, or null. */
export const droppedTakeClip = (event) => {
  try {
    const found = JSON.parse(event.dataTransfer.getData(DRAG_TYPE) || "null");
    return found?.take && found?.clip ? found : null;
  } catch {
    return null;
  }
};
