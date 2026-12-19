import React, { useState } from "react";
import { Button, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { useUiTranslation } from "../../i18n";

export default function ForkTake({ take, limits, locked, create }) {
  const { t } = useUiTranslation();
  const keys = take.plan.keyframes;
  const [start, setStart] = useState(0);
  const [end, setEnd] = useState(keys.length - 1);
  const [brief, setBrief] = useState("");
  const [duration, setDuration] = useState(limits.segment_s);
  const ready = keys.slice(start, end + 1).every((k) => k.status === "done" && k.url);
  const range = (take.settings.engine || "single_pass") === "single_pass" && take.settings.prompt_schedule !== "stretches";
  const extend = take.final_url && !take.final_stale;
  return <Stack spacing={2}>
    {range && <>
      <Typography>{t("longTake.tools.rangeHint")}</Typography>
      <Stack direction="row" spacing={2}>
        <TextField select fullWidth value={start} label={t("longTake.tools.from")}
          onChange={(e) => { setStart(e.target.value); setEnd(Math.max(end, e.target.value + 1)); }}>
          {keys.slice(0, -1).map((k) => <MenuItem key={k.index} value={k.index}>#{k.index + 1} · {k.t} s</MenuItem>)}
        </TextField>
        <TextField select fullWidth value={end} label={t("longTake.tools.to")} onChange={(e) => setEnd(e.target.value)}>
          {keys.slice(start + 1).map((k) => <MenuItem key={k.index} value={k.index}>#{k.index + 1} · {k.t} s</MenuItem>)}
        </TextField>
      </Stack>
      <Button variant="outlined" disabled={locked || !ready || keys[end].t - keys[start].t < limits.min_s}
        onClick={() => create({ mode: "range", start, end })}>{t("longTake.tools.range")}</Button>
    </>}
    {extend && <>
      <Typography>{t("longTake.tools.continueHint")}</Typography>
      <TextField label={t("longTake.tools.next")} multiline minRows={2} value={brief} onChange={(e) => setBrief(e.target.value)} />
      <TextField select label={t("longTake.tools.duration")} value={duration} onChange={(e) => setDuration(e.target.value)}>
        {limits.lengths.map((l) => <MenuItem key={l.duration_s} value={l.duration_s}>{l.duration_s} s</MenuItem>)}
      </TextField>
      <Button variant="contained" disabled={locked || !brief.trim()}
        onClick={() => create({ mode: "continue", brief, duration_s: duration })}>{t("longTake.tools.continue")}</Button>
    </>}
  </Stack>;
}
