import React from "react";
import { Alert, Tooltip } from "@mui/material";
import { useUiTranslation } from "../../i18n";
import useNoGpu from "../../hooks/useNoGpu";

// Features a machine without a GPU cannot run, each with its own sentence in
// layoutCommon.gpuGate.noGpu (docs/HARDWARE.md, Tier A).
const NO_GPU_FEATURES = ["images", "imageEdit", "video", "musicVideo", "filmCrew", "upscaling"];

/**
 * @param {boolean} [gpuBusy] - GPU held or cooling down (preferred)
 * @param {boolean} [gpuBlocked] - Legacy alias for gpuBusy when queueMode is false
 * @param {string}  [blockReason] - plain sentence from useJobsGate ("A video is rendering")
 * @param {string}  [blockDetail] - the holder's kind and id; shown only in a tooltip
 * @param {boolean} [queueMode] - Queue-backed surfaces: informational, not a hard block
 * @param {string}  [needsGpu] - the feature on this surface (one of NO_GPU_FEATURES);
 *   on a machine with no GPU the banner says so instead of the busy state
 */
export default function GpuGateBanner({
  gpuBusy,
  gpuBlocked,
  blockReason,
  blockDetail,
  queueMode = false,
  needsGpu,
}) {
  const { t } = useUiTranslation();
  const noGpu = useNoGpu();
  if (noGpu && NO_GPU_FEATURES.includes(needsGpu)) {
    return (
      <Alert severity="warning" sx={{ mb: 1 }}>
        {t(`layoutCommon.gpuGate.noGpu.${needsGpu}`)} {t("layoutCommon.gpuGate.noGpu.works")}
      </Alert>
    );
  }
  const busy = gpuBusy ?? gpuBlocked;
  if (!busy || !blockReason) return null;

  const text = queueMode
    ? t("layoutCommon.gpuGate.queued", { reason: blockReason })
    : t("layoutCommon.gpuGate.blocked", { reason: blockReason });

  const alert = (
    <Alert severity="info" sx={{ mb: 1 }}>
      {text}
    </Alert>
  );
  if (!blockDetail) return alert;
  return (
    <Tooltip title={t("layoutCommon.gpuGate.job", { detail: blockDetail })} arrow>
      {alert}
    </Tooltip>
  );
}