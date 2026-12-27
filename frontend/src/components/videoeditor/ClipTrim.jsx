// Trimming one clip of a cut by hand: the clip plays here, and "Start here" /
// "End here" keep the part between the two moments. `trim` is [from, to] in
// seconds into the clip, `to` null for the clip's end; no trim is the whole clip.
import React, { useEffect, useRef, useState } from "react";
import { Box, Button, Stack, Typography } from "@mui/material";
import { useUiTranslation } from "../../i18n";

const SHORTEST_S = 0.1;

/** Seconds as the card shows them: 4.2 s. */
export const trimSeconds = (s) => `${(Math.round(s * 10) / 10).toFixed(1)} s`;

/** The trim after "Start here" at `at`: an end that is no longer after the start is dropped. */
export const trimFrom = (trim, at) => {
  const end = trim?.[1] ?? null;
  const from = Math.max(0, at);
  return [from, end !== null && end - from >= SHORTEST_S ? end : null];
};

/** The trim after "End here" at `at`, or null when that would leave nothing to play. */
export const trimTo = (trim, at) => {
  const from = trim?.[0] ?? 0;
  return at - from >= SHORTEST_S ? [from, at] : null;
};

/** A trim that keeps the whole clip is no trim. */
export const trimOrWhole = (trim, length) =>
  (trim && trim[0] <= 0 && (trim[1] === null || (length > 0 && trim[1] >= length - 0.001)) ? null : trim);

const ClipTrim = ({ src, trim, onChange }) => {
  const { t } = useUiTranslation();
  const video = useRef(null);
  const [length, setLength] = useState(null);
  const [note, setNote] = useState(null);
  const from = trim?.[0] ?? 0;
  const to = trim?.[1] ?? null;
  const now = () => video.current?.currentTime ?? 0;

  const endHere = () => {
    const next = trimTo(trim, now());
    setNote(next ? null : t("videoEditor.tools.cut.trimEndBeforeStart"));
    if (next) onChange(trimOrWhole(next, length));
  };

  // The preview plays the kept part: it starts at the start and stops at the end.
  // timeupdate comes about four times a second, so while the clip plays the end is looked for on every frame.
  const end = useRef(to);
  end.current = to;
  const watching = useRef(0);
  const stopAtEnd = () => {
    const el = video.current;
    if (!el || el.paused || end.current === null || el.currentTime < end.current) return false;
    el.pause();
    el.currentTime = end.current;
    return true;
  };
  const watch = () => {
    cancelAnimationFrame(watching.current);
    const el = video.current;
    if (!el || el.paused || stopAtEnd()) return;
    watching.current = requestAnimationFrame(watch);
  };
  useEffect(() => () => cancelAnimationFrame(watching.current), []);
  const onPlay = () => {
    const el = video.current;
    if (el && (el.currentTime < from || (to !== null && el.currentTime >= to))) el.currentTime = from;
    watch();
  };

  return (
    <Box sx={{ pl: 2.5, pb: 1 }}>
      <video ref={video} src={src} controls preload="metadata" onTimeUpdate={stopAtEnd} onPlay={onPlay}
        onLoadedMetadata={(e) => setLength(e.currentTarget.duration)}
        style={{ width: "100%", maxHeight: 200, background: "#000", borderRadius: 4 }} />
      <Stack direction="row" spacing={1} sx={{ mt: 0.5, alignItems: "center", flexWrap: "wrap", rowGap: 0.5 }}>
        <Button size="small" variant="outlined" sx={{ textTransform: "none" }}
          onClick={() => { setNote(null); onChange(trimOrWhole(trimFrom(trim, now()), length)); }}>
          {t("videoEditor.tools.cut.trimStartHere")}
        </Button>
        <Button size="small" variant="outlined" sx={{ textTransform: "none" }} onClick={endHere}>
          {t("videoEditor.tools.cut.trimEndHere")}
        </Button>
        {trim && (
          <Button size="small" sx={{ textTransform: "none" }} onClick={() => { setNote(null); onChange(null); }}>
            {t("videoEditor.tools.cut.trimWhole")}
          </Button>
        )}
      </Stack>
      <Typography variant="caption" sx={{ display: "block", mt: 0.5, opacity: 0.75 }}>
        {note || (trim
          ? t("videoEditor.tools.cut.trimKept", { from: trimSeconds(from), to: to !== null ? trimSeconds(to) : (length ? trimSeconds(length) : t("videoEditor.tools.cut.trimTheEnd")) })
          : t("videoEditor.tools.cut.trimHint"))}
      </Typography>
    </Box>
  );
};

export default ClipTrim;
