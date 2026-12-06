// frontend/src/components/images/EditLoraPicker.jsx
// The Image Edit page's LoRA picks: the LoRAs added in Manage Image Models that
// stack on the editing model in use, each off until it is turned on, with its
// own strength and its trigger words. Words reach the prompt only on a click.

import React from "react";
import { Box, Button, Chip, Slider, Typography } from "@mui/material";
import { promptHasWord, triggerWordsOf } from "../../utils/loraTriggerWords";

const linkButtonSx = { textTransform: "none", minWidth: 0, py: 0, verticalAlign: "baseline" };

const EditLoraPicker = ({
  loras, family, familyLabel, selected, strengths, range, max,
  onToggle, onStrength, prompt, onAddWords, onManage, t,
}) => {
  const installed = loras.filter((l) => l.is_downloaded && !l.commercial_blocked);
  const applicable = installed.filter((l) => (l.applies_to || []).includes(family));
  const others = installed.length - applicable.length;
  const notInstalled = loras.filter((l) => !l.is_downloaded).length;
  const onCount = applicable.filter((l) => selected.includes(l.id)).length;

  return (
    <Box>
      <Typography variant="subtitle2" sx={{ mb: 0.5 }}>{t("imageEdit.loras.title")}</Typography>
      {applicable.length === 0 ? (
        <Typography variant="caption" sx={{ color: "text.secondary", display: "block" }}>
          {t("imageEdit.loras.none", { family: familyLabel })}{" "}
          <Button size="small" variant="text" onClick={onManage} sx={linkButtonSx}>
            {t("imageEdit.loras.add")}
          </Button>
        </Typography>
      ) : (
        <>
          <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mb: 0.5 }}>
            {t("imageEdit.loras.help", { family: familyLabel })}
          </Typography>
          <Box sx={{ display: "flex", flexDirection: "column", gap: 0.75 }}>
            {applicable.map((lora) => {
              const on = selected.includes(lora.id);
              const full = !on && onCount >= max;
              const words = triggerWordsOf(lora);
              const missing = words.filter((w) => !promptHasWord(prompt, w));
              const strength = Number(strengths[lora.id] ?? lora.strength ?? 0.8);
              return (
                <Box key={lora.id} sx={{ display: "flex", alignItems: "center", flexWrap: "wrap", columnGap: 1.5, rowGap: 0.25 }}>
                  <Chip
                    label={lora.name}
                    size="small"
                    color={on ? "primary" : "default"}
                    variant={on ? "filled" : "outlined"}
                    disabled={full}
                    onClick={() => onToggle(lora.id)}
                  />
                  {on && (
                    <Box sx={{ display: "flex", alignItems: "center", gap: 1, minWidth: 190, flex: "1 1 190px", maxWidth: 320 }}>
                      <Slider
                        size="small"
                        value={strength}
                        min={range.min}
                        max={range.max}
                        step={0.05}
                        onChange={(_e, value) => onStrength(lora.id, Number(value))}
                        aria-label={t("imageEdit.loras.strengthOf", { name: lora.name })}
                      />
                      <Typography variant="caption" sx={{ color: "text.secondary", width: 34, flexShrink: 0 }}>
                        {strength.toFixed(2)}
                      </Typography>
                    </Box>
                  )}
                  {words.length > 0 && (
                    <Typography variant="caption" sx={{ color: "text.secondary", overflowWrap: "anywhere" }}>
                      {t("imagesBatch.advanced.triggerWords", { words: words.join(", ") })}
                    </Typography>
                  )}
                  {words.length > 0 && on && onAddWords && (
                    <Button size="small" variant="text" disabled={missing.length === 0}
                      onClick={() => onAddWords(missing)} sx={linkButtonSx}>
                      {missing.length ? t("imagesBatch.advanced.addTriggerWords") : t("imagesBatch.advanced.triggerWordsIn")}
                    </Button>
                  )}
                </Box>
              );
            })}
          </Box>
          {onCount >= max && (
            <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mt: 0.5 }}>
              {t("imageEdit.loras.max", { count: max })}
            </Typography>
          )}
        </>
      )}
      {others > 0 && (
        <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mt: 0.5 }}>
          {t("imageEdit.loras.forOtherModels", { count: others, family: familyLabel })}
        </Typography>
      )}
      {(notInstalled > 0 || applicable.length > 0) && (
        <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mt: 0.5 }}>
          {notInstalled > 0 && `${t("imagesBatch.advanced.lorasNotInstalled", { count: notInstalled })} `}
          <Button size="small" variant="text" onClick={onManage} sx={linkButtonSx}>
            {t("imagesBatch.current.manageModels")}
          </Button>
        </Typography>
      )}
    </Box>
  );
};

export default EditLoraPicker;
