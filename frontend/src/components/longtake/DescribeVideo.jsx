// "Describe the video" on a new take: one description becomes a row of
// separate shots joined by cuts. Shape, speed, models and cast are the form's.
import React, { useState } from "react";
import { Box, Button, CircularProgress, FormControl, InputLabel, MenuItem, Select, Stack, TextField, Typography } from "@mui/material";
import { useUiTranslation } from "../../i18n";

const SHOT_COUNTS = [2, 3, 4, 6, 8, 12];

export default function DescribeVideo({ shotSeconds, maxSeconds, busy, onWrite }) {
  const { t } = useUiTranslation();
  const [text, setText] = useState("");
  const [shots, setShots] = useState(4);
  const counts = SHOT_COUNTS.filter((count) => count * shotSeconds <= maxSeconds);
  const write = () => onWrite({ brief: text.trim(), durationS: shots * shotSeconds });
  return (
    <Stack spacing={1.25} data-testid="describe-video">
      <Typography variant="subtitle2">{t("longTake.describe.title")}</Typography>
      <TextField
        variant="filled"
        size="small"
        fullWidth
        multiline
        minRows={2}
        maxRows={6}
        label={t("longTake.describe.label")}
        helperText={t("longTake.describe.help")}
        value={text}
        disabled={busy}
        onChange={(e) => setText(e.target.value)}
      />
      <Box sx={{ display: "flex", alignItems: "center", gap: 1.25, flexWrap: "wrap" }}>
        <FormControl variant="filled" size="small" sx={{ minWidth: 180 }}>
          <InputLabel id="describe-length">{t("longTake.describe.length")}</InputLabel>
          <Select labelId="describe-length" value={shots} disabled={busy} onChange={(e) => setShots(e.target.value)}>
            {counts.map((count) => (
              <MenuItem key={count} value={count}>{t("longTake.describe.shots", { count, seconds: Math.round(count * shotSeconds) })}</MenuItem>
            ))}
          </Select>
        </FormControl>
        <Box sx={{ flex: 1 }} />
        <Button
          variant="contained"
          disabled={busy || !text.trim()}
          startIcon={busy ? <CircularProgress size={16} color="inherit" /> : null}
          onClick={write}
        >
          {t("longTake.describe.write")}
        </Button>
      </Box>
    </Stack>
  );
}
