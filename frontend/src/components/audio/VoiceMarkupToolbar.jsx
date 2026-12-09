import React from "react";
import PropTypes from "prop-types";
import { Box, Button, Chip, Stack, Tooltip, Typography } from "@mui/material";
import { MenuBook as GuideIcon } from "@mui/icons-material";
import { PAUSE_PRESETS, TOOLBAR_EMOTION_CHIPS, TURBO_REACTION_TAGS } from "../../utils/voiceMarkup";
import { useUiTranslation } from "../../i18n";

// Chips under the Voice script box that put markup at the caret. A tag the
// chosen model does not use is dimmed, not hidden: the script keeps it and the
// model leaves it out of the read, so switching models brings it back.
const VoiceMarkupToolbar = ({ emotionsUsed, reactionsUsed, onInsertPoint, onWrapEmotion, onOpenGuide }) => {
  const { t } = useUiTranslation();

  const row = (label, hint, active, chips) => (
    <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.5, alignItems: "center" }}>
      <Tooltip title={hint}>
        <Typography variant="caption" sx={{ color: "text.secondary", minWidth: 72, opacity: active ? 1 : 0.6 }}>
          {label}
        </Typography>
      </Tooltip>
      {chips}
    </Box>
  );

  const chip = (key, label, onClick, active, hint) => (
    <Tooltip key={key} title={hint}>
      <Chip
        label={label}
        size="small"
        variant="outlined"
        clickable
        // Keeps the caret in the script box, where the tag goes.
        onMouseDown={(e) => e.preventDefault()}
        onClick={onClick}
        sx={{
          fontFamily: "monospace",
          fontSize: "0.72rem",
          opacity: active ? 1 : 0.5,
          borderStyle: active ? "solid" : "dashed",
        }}
      />
    </Tooltip>
  );

  return (
    <Box sx={{ p: 1.25, borderRadius: 2, border: "1px solid", borderColor: "divider" }}>
      <Stack direction="row" sx={{ alignItems: "center", justifyContent: "space-between", mb: 0.75 }}>
        <Typography variant="caption" sx={{ fontWeight: "bold", color: "text.secondary" }}>
          {t("audio.voiceMarkup.toolbarTitle")}
        </Typography>
        <Button size="small" startIcon={<GuideIcon fontSize="small" />} onClick={onOpenGuide} sx={{ textTransform: "none", py: 0.25 }}>
          {t("audio.voiceMarkup.guideButton")}
        </Button>
      </Stack>
      <Stack spacing={0.75}>
        {row(
          t("audio.voiceMarkup.pauses"),
          t("audio.voiceMarkup.pauseTag"),
          true,
          PAUSE_PRESETS.map((dur) => chip(dur, `[pause ${dur}]`, () => onInsertPoint(`[pause ${dur}]`), true, t("audio.voiceMarkup.pauseTag"))),
        )}
        {row(
          t("audio.voiceMarkup.emotions"),
          emotionsUsed ? t("audio.voiceMarkup.wrapHint") : t("audio.voiceMarkup.emotionsOffHint"),
          emotionsUsed,
          TOOLBAR_EMOTION_CHIPS.map((emo) => chip(
            emo,
            `[${emo}]`,
            () => onWrapEmotion(emo),
            emotionsUsed,
            emotionsUsed
              ? `${t(`audio.voiceMarkup.feel.${emo}`)}. ${t("audio.voiceMarkup.wrapHint")}`
              : t("audio.voiceMarkup.emotionsOffHint"),
          )),
        )}
        {row(
          t("audio.voiceMarkup.reactions"),
          reactionsUsed ? t("audio.voiceMarkup.reactionsTurboHint") : t("audio.voiceMarkup.reactionsOffHint"),
          reactionsUsed,
          TURBO_REACTION_TAGS.map((tag) => chip(
            tag,
            `[${tag}]`,
            () => onInsertPoint(`[${tag}]`),
            reactionsUsed,
            reactionsUsed ? t("audio.voiceMarkup.reactionsTurboHint") : t("audio.voiceMarkup.reactionsOffHint"),
          )),
        )}
      </Stack>
    </Box>
  );
};

VoiceMarkupToolbar.propTypes = {
  emotionsUsed: PropTypes.bool.isRequired,
  reactionsUsed: PropTypes.bool.isRequired,
  onInsertPoint: PropTypes.func.isRequired,
  onWrapEmotion: PropTypes.func.isRequired,
  onOpenGuide: PropTypes.func.isRequired,
};

export default VoiceMarkupToolbar;
