import React, { useState } from "react";
import { Box, Button, Stack, TextField, Typography } from "@mui/material";
import { useUiTranslation } from "../../i18n";

export default function FollowBuilder({ plan, disabled, onSubject, onChange }) {
  const { t } = useUiTranslation();
  const [subject, setSubject] = useState(plan.subject || "");
  const dirty = subject.trim() && subject.trim() !== (plan.subject || "");
  return (
    <Stack spacing={1} sx={{ mt: 1 }}>
      <TextField
        label={t("longTake.follow.subject")}
        helperText={t("longTake.follow.hint")}
        value={subject}
        disabled={disabled}
        onChange={(e) => setSubject(e.target.value)}
        multiline
        maxRows={3}
        size="small"
        slotProps={{ htmlInput: { maxLength: 200 } }}
      />
      {dirty && <Button disabled={disabled} onClick={() => onSubject(subject.trim())}>
        {t("longTake.follow.apply")}
      </Button>}
      <Box component="ol" sx={{ m: 0, p: 0, listStyle: "none" }}>
        {plan.keyframes.map((key) => {
          const edit = key.source === "edit";
          const label = edit ? t("longTake.follow." + (key.change_kind || "other")) : t("longTake.source." + key.source);
          return (
            <Box component="li" key={key.index} sx={{ display: "flex", gap: 1, alignItems: "baseline", borderTop: 1, borderColor: "divider", py: 0.5 }}>
              <Typography variant="caption" sx={{ minWidth: "6ch" }}>{key.t} s</Typography>
              {edit ? <Button size="small" disabled={disabled} onClick={() => onChange(key)}
                aria-label={t("longTake.follow.edit", { number: key.index + 1 })}>{label}</Button> :
                <Typography variant="caption">{label}</Typography>}
              <Typography variant="caption" sx={{ flex: 1, overflowWrap: "anywhere" }}>
                {edit ? key.change || t("longTake.follow.pending") : key.frame}
              </Typography>
            </Box>
          );
        })}
      </Box>
    </Stack>
  );
}
