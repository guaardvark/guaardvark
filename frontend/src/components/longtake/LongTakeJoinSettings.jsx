// The settings that work on a take's joins, behind a closed section of the
// Long Take page. A new take starts at the backend's values ("off" in the
// ranges: a softer keyframe strength, the rest off); the count in the title is
// of settings away from those. A change is saved when its field is left and
// sends the take back to render.
import React, { useEffect, useState } from "react";
import { Box, Button, Collapse, TextField, Typography } from "@mui/material";
import { useUiTranslation } from "../../i18n";
import { JOIN_KEYS, joinDraft, joinValue, joinsChanged } from "./joinSettings";

const draftsOf = (settings, ranges) =>
  Object.fromEntries(JOIN_KEYS.filter((key) => ranges[key]).map((key) => [key, joinDraft(settings?.[key] ?? ranges[key].off)]));

// settings: the take's settings. ranges: { <key>: { min, max, off, whole } } as
// the backend lists them. onChange({ <key>: value }): value null means off.
export default function LongTakeJoinSettings({ settings, ranges, disabled, onChange }) {
  const { t } = useUiTranslation();
  const [open, setOpen] = useState(false);
  const [drafts, setDrafts] = useState(() => draftsOf(settings, ranges || {}));

  useEffect(() => {
    setDrafts(draftsOf(settings, ranges || {}));
  }, [settings, ranges]);

  const keys = JOIN_KEYS.filter((key) => ranges?.[key]);
  if (!keys.length) return null;
  const changed = joinsChanged(settings, ranges);

  const save = (key) => {
    const range = ranges[key];
    const stored = settings?.[key] ?? range.off;
    const value = joinValue(drafts[key], range);
    if (value === undefined || (value ?? range.off) === stored) {
      setDrafts((current) => ({ ...current, [key]: joinDraft(stored) }));
      return;
    }
    onChange({ [key]: value });
  };

  return (
    <Box>
      <Button size="small" color="inherit" onClick={() => setOpen((was) => !was)} sx={{ px: 0.5, textTransform: "none", opacity: 0.8 }}>
        {changed ? t("longTake.joins.titleChanged", { count: changed }) : t("longTake.joins.title")}
      </Button>
      <Collapse in={open} unmountOnExit>
        <Typography variant="caption" sx={{ display: "block", opacity: 0.7, mb: 1 }}>
          {t("longTake.joins.intro")}
        </Typography>
        <Box sx={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(190px, 1fr))", gap: 1.25 }}>
          {keys.map((key) => (
            <TextField
              key={key}
              variant="filled"
              size="small"
              type="number"
              label={t(`longTake.joins.fields.${key}.label`)}
              helperText={t(`longTake.joins.fields.${key}.help`, { min: ranges[key].min, max: ranges[key].max })}
              error={joinValue(drafts[key] ?? "", ranges[key]) === undefined}
              value={drafts[key] ?? ""}
              disabled={disabled}
              onChange={(e) => setDrafts((current) => ({ ...current, [key]: e.target.value }))}
              onBlur={() => save(key)}
              slotProps={{ htmlInput: { min: ranges[key].min, max: ranges[key].max, step: ranges[key].whole ? 1 : 0.05 } }}
            />
          ))}
        </Box>
      </Collapse>
    </Box>
  );
}
