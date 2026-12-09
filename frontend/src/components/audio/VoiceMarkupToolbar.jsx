import React from "react";
import PropTypes from "prop-types";
import { Box, Button, Chip, Stack, Tooltip, Typography } from "@mui/material";
import { MenuBook as GuideIcon } from "@mui/icons-material";
import {
  PAUSE_PRESETS,
  TOOLBAR_EMOTION_CHIPS,
  TURBO_REACTION_TAGS,
  VOICE_EMOTION_PRESETS,
} from "../../utils/voiceMarkup";
import { useUiTranslation } from "../../i18n";

const VoiceMarkupToolbar = ({
  engine,
  chatterboxModel,
  hasReactions,
  onInsertPoint,
  onWrapEmotion,
  onOpenLegend,
  onSwitchToTurbo,
}) => {
  const { t } = useUiTranslation();
  const isKokoro = engine === "kokoro";
  const isTurbo = !isKokoro && chatterboxModel === "turbo";
  const emotionsActive = !isKokoro && !isTurbo;

  return (
    <Box
      sx={{
        p: 1.25,
        borderRadius: 2,
        bgcolor: "rgba(255,255,255,0.03)",
        border: "1px solid rgba(255,255,255,0.08)",
      }}
    >
      <Stack direction="row" sx={{ alignItems: "center", justifyContent: "space-between", mb: 1 }}>
        <Typography variant="caption" sx={{ fontWeight: "bold", color: "text.secondary" }}>
          {t("audio.voice.markupToolbarTitle")}
        </Typography>
        <Button
          size="small"
          startIcon={<GuideIcon fontSize="small" />}
          onClick={onOpenLegend}
          sx={{ textTransform: "none", py: 0.25 }}
        >
          {t("audio.voice.markupLegendButton")}
        </Button>
      </Stack>

      <Stack spacing={0.75}>
        <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.5, alignItems: "center" }}>
          <Typography variant="caption" sx={{ color: "text.secondary", minWidth: 66 }}>
            {t("audio.voice.markupPauses")}
          </Typography>
          {PAUSE_PRESETS.map((dur) => (
            <Chip
              key={dur}
              label={`[pause ${dur}]`}
              size="small"
              variant="outlined"
              clickable
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => onInsertPoint(`[pause ${dur}]`)}
              sx={{ fontFamily: "monospace", fontSize: "0.72rem" }}
            />
          ))}
        </Box>

        <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.5, alignItems: "center" }}>
          <Tooltip
            title={
              emotionsActive
                ? t("audio.voice.markupEmotionsHint")
                : t("audio.voice.markupEmotionsFilteredHint")
            }
          >
            <Typography
              variant="caption"
              sx={{
                color: "text.secondary",
                minWidth: 66,
                opacity: emotionsActive ? 1 : 0.6,
              }}
            >
              {t("audio.voice.markupEmotions")}
            </Typography>
          </Tooltip>
          {TOOLBAR_EMOTION_CHIPS.map((emo) => (
            <Tooltip
              key={emo}
              title={
                emotionsActive
                  ? `${VOICE_EMOTION_PRESETS[emo]?.note || emo} — wraps selection`
                  : t("audio.voice.markupEmotionsFilteredHint")
              }
            >
              <Chip
                label={`[${emo}]`}
                size="small"
                variant="outlined"
                clickable
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => onWrapEmotion(emo)}
                sx={{
                  fontFamily: "monospace",
                  fontSize: "0.72rem",
                  opacity: emotionsActive ? 1 : 0.45,
                  borderColor: emotionsActive ? "rgba(156, 39, 176, 0.5)" : undefined,
                }}
              />
            </Tooltip>
          ))}
        </Box>

        <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.5, alignItems: "center" }}>
          <Tooltip
            title={
              isTurbo
                ? t("audio.voice.markupReactionsTurboHint")
                : t("audio.voice.markupReactionsFilteredHint")
            }
          >
            <Typography
              variant="caption"
              sx={{
                color: "text.secondary",
                minWidth: 66,
                opacity: isTurbo ? 1 : 0.6,
              }}
            >
              {t("audio.voice.markupReactions")}
            </Typography>
          </Tooltip>
          {TURBO_REACTION_TAGS.map((tag) => (
            <Tooltip
              key={tag}
              title={
                isTurbo
                  ? t("audio.voice.markupReactionsTurboHint")
                  : t("audio.voice.markupReactionsFilteredHint")
              }
            >
              <Chip
                label={`[${tag}]`}
                size="small"
                variant={isTurbo ? "outlined" : "outlined"}
                clickable
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => onInsertPoint(`[${tag}]`)}
                sx={{
                  fontFamily: "monospace",
                  fontSize: "0.72rem",
                  opacity: isTurbo ? 1 : 0.45,
                  borderStyle: isTurbo ? "solid" : "dashed",
                }}
              />
            </Tooltip>
          ))}
          {hasReactions && !isTurbo && !isKokoro && onSwitchToTurbo && (
            <Button
              size="small"
              onClick={onSwitchToTurbo}
              sx={{ textTransform: "none", fontSize: "0.72rem", ml: 0.5, py: 0 }}
            >
              {t("audio.voice.useTurboForReactions")}
            </Button>
          )}
        </Box>
      </Stack>
    </Box>
  );
};

VoiceMarkupToolbar.propTypes = {
  engine: PropTypes.string.isRequired,
  chatterboxModel: PropTypes.string.isRequired,
  hasReactions: PropTypes.bool,
  onInsertPoint: PropTypes.func.isRequired,
  onWrapEmotion: PropTypes.func.isRequired,
  onOpenLegend: PropTypes.func.isRequired,
  onSwitchToTurbo: PropTypes.func,
};

export default VoiceMarkupToolbar;
