// frontend/src/components/videogen/CutQualityList.jsx
// The quality check of each rendered music-video cut (backend
// music_video_tasks._cut_quality): its flags, and for a cut the check held,
// the reason with Approve and Re-render. The video is assembled only once no
// cut is held. A singing cut also shows its lip-sync score here, and one whose
// mouth is off the voice can be rendered again.

import React from "react";
import { Box, Chip, Stack, Tooltip, Typography } from "@mui/material";
import QualityFlagsPill from "./QualityFlagsPill";
import VlmReviewPill from "./VlmReviewPill";
import ColourMatchPill from "./ColourMatchPill";
import KeyframeMatchPill from "./KeyframeMatchPill";
import ClipReviewHold, { ReviewStatePill } from "./ClipReviewHold";
import { ActionButton } from "../settings/ui";
import { lipSyncChip, lipSyncOffVoice } from "../../utils/lipSync";
import { useUiTranslation } from "../../i18n";

/**
 * @param {object[]} clips       the music video's clips (index, status, quality, review, lip_sync)
 * @param {Function} onApprove   (index) => keep the held cut
 * @param {Function} onRerender  (index) => render it again
 * @param {boolean}  [busy]
 * @param {Function} [clipUrl]   (index) => URL of the rendered cut, played on a held cut
 */
const CutQualityList = ({ clips, onApprove, onRerender, busy = false, clipUrl }) => {
  const { t } = useUiTranslation();
  const checked = (clips || []).filter((c) => c && c.status === "done" && (c.quality || c.review || c.lip_sync));
  if (checked.length === 0) return null;
  const held = checked.filter((c) => c.review?.state === "needs_review");
  return (
    <Box sx={{ mb: 2 }}>
      <Typography variant="subtitle2" gutterBottom>
        {t("video.cutQuality.title")}
        {held.length > 0 ? ` — ${t("video.cutQuality.held", { count: held.length })}` : ""}
      </Typography>
      <Stack spacing={1}>
        {checked.map((c) => {
          const lips = lipSyncChip(c.lip_sync);
          const notChecked = !c.quality || c.quality.checked === false
            || (c.quality.frames?.readable === false && !(c.quality.flags || []).length);
          return (
          <Box key={c.index}>
            <Stack direction="row" spacing={0.5} sx={{ alignItems: "center", flexWrap: "wrap" }}>
              <Typography variant="body2" sx={{ mr: 0.5 }}>{t("video.cutQuality.cut", { index: c.index })}</Typography>
              <ReviewStatePill review={c.review} />
              <QualityFlagsPill quality={c.quality} />
              <KeyframeMatchPill quality={c.quality} />
              <ColourMatchPill quality={c.quality} />
              <VlmReviewPill review={c.quality?.vlm_review} />
              {lips && (
                <Tooltip title={lips.tooltip}>
                  <Chip size="small" variant="outlined" color={lips.color} label={lips.label} />
                </Tooltip>
              )}
              {!c.review && !(c.quality?.flags || []).length && (
                <Typography variant="caption" sx={{ color: "text.secondary" }}>
                  {t(notChecked ? "video.cutQuality.notChecked" : "video.cutQuality.noProblems")}
                </Typography>
              )}
            </Stack>
            {c.review?.state !== "needs_review" && lipSyncOffVoice(c.lip_sync) && (
              <Box sx={{ mt: 0.5 }}>
                <ActionButton onClick={() => onRerender(c.index)} disabled={busy}
                  tooltip={t("videoGenerator.lipSync.rerenderTooltip")}>
                  {t("videoGenerator.lipSync.rerender")}
                </ActionButton>
              </Box>
            )}
            {clipUrl && c.review?.state === "needs_review" && (
              <Box
                component="video"
                controls
                muted
                loop
                preload="metadata"
                src={clipUrl(c.index)}
                sx={{ display: "block", width: "100%", maxWidth: 480, mt: 0.5, borderRadius: 1, background: "#000" }}
              />
            )}
            <ClipReviewHold
              review={c.review}
              busy={busy}
              onApprove={() => onApprove(c.index)}
              onRerender={() => onRerender(c.index)}
              heldText={t("video.cutQuality.heldUntilApproved")}
            />
          </Box>
          );
        })}
      </Stack>
    </Box>
  );
};

export default CutQualityList;
