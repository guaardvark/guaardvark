// The Video Gen Results card: what is rendering and what has been made. The
// queue (only while it holds something), the open batch with its live progress
// and its clips, and the library, as plain sections of the one card.

import React, { memo, useMemo } from "react";
import {
  Box,
  Typography,
  Button,
  Grid,
  Stack,
  Chip,
  IconButton,
  Tooltip,
  Card,
  LinearProgress,
} from "@mui/material";
import BatchLibraryGrid from "../BatchLibraryGrid";
import ResultsList, { aboveListBodySx, aboveListSectionSx } from "../../results/ResultsList";
import QualityFlagsPill from "../QualityFlagsPill";
import LipSyncPill, { BetterRenderButtons, CinemaNote } from "../LipSyncPill";
import VlmReviewPill from "../VlmReviewPill";
import ColourMatchPill from "../ColourMatchPill";
import KeyframeMatchPill from "../KeyframeMatchPill";
import ClipReviewHold, { ReviewStatePill } from "../ClipReviewHold";
import RenderFailureNote from "../RenderFailureNote";
import LiveLatentPreview from "../LiveLatentPreview";
import { videoGenStageLabel } from "../stageLabels";
import {
  PlayArrow as PlayIcon,
  Refresh as RefreshIcon,
  Download as DownloadIcon,
  VideoLibrary as VideoIcon,
  DriveFileRenameOutline as RenameIcon,
  Settings as SettingsIcon,
  Close as CloseIcon,
  Pause as PauseIcon,
  OpenInNew as OpenInNewIcon,
  StopCircleOutlined as CancelIcon,
} from "@mui/icons-material";
import { formatUiError } from "../../../utils/uiError";
import EntityContextMenu from "../../common/EntityContextMenu";
import { API_BASE, batchStatusLabel, PathFromUrl, encodePathSegments } from "../videoGenPage";
import { useUiTranslation } from "../../../i18n";
import useContextMenu from "../../../hooks/useContextMenu";
import { useUnifiedProgress } from "../../../contexts/UnifiedProgressContext";

const sectionHeadSx = { display: "flex", alignItems: "center", gap: 0.5, mb: 0.75, minHeight: 30 };
const sectionTitleSx = { color: "text.secondary", lineHeight: 1.6, minWidth: 0 };
// The queue rows scroll past this height, as BatchQueuePanel's dense rows do, so
// a long queue never crowds the library out.
export const queueStripSx = { maxHeight: 172, overflowY: "auto", pr: 0.25 };

const statusColor = (status) =>
  status === "running" ? "primary"
  : status === "completed" ? "success"
  : status === "error" ? "error"
  : status === "cancelled" || status === "paused" ? "warning"
  : "default";

const ToolIcon = ({ title, onClick, color, disabled, children, testId }) => (
  <Tooltip title={title} arrow>
    <span>
      <IconButton size="small" onClick={onClick} color={color} disabled={disabled} aria-label={title} data-testid={testId}>
        {children}
      </IconButton>
    </span>
  </Tooltip>
);

/** The batch queue, one dense row per batch. */
export function QueueStrip({ queue, confirmCancelBatch, handleClearCompletedQueue, handlePauseBatch, handleResumeBatch }) {
  const { t } = useUiTranslation();
  const active = queue.filter((q) => ["queued", "running", "pending"].includes(q.status)).length;
  return (
    <Box>
      <Box sx={sectionHeadSx}>
        <Typography variant="overline" noWrap sx={sectionTitleSx}>
          {t("videoGenerator.queue.title")}
        </Typography>
        <Typography variant="caption" sx={{ color: "text.secondary", flex: 1 }}>
          {t("videoGenerator.queue.active", { count: active })}
        </Typography>
        {queue.some((q) => ["completed", "error", "cancelled"].includes(q.status)) && (
          <Button size="small" onClick={handleClearCompletedQueue} sx={{ textTransform: "none", fontSize: "0.75rem", py: 0.25 }}>
            {t("videoGenerator.queue.clearCompleted")}
          </Button>
        )}
      </Box>
      <Stack spacing={0.5} sx={queueStripSx} data-testid="video-queue-strip">
        {queue.map((q, idx) => {
          const pct = q.total_videos > 0 ? Math.round(((q.completed_videos + q.failed_videos) / q.total_videos) * 100) : 0;
          const cancellable = q.status === "queued" || q.status === "running" || q.status === "paused";
          const pausing = Boolean(q.pause_requested);
          const pausable = (q.status === "queued" || q.status === "running") && !pausing;
          const resumable = q.status === "paused" || pausing;
          return (
            <Box
              key={q.batch_id}
              sx={{
                px: 1,
                py: 0.5,
                border: "1px solid",
                borderColor: q.is_running ? "primary.main" : "divider",
                borderRadius: 1,
                bgcolor: q.is_running ? "action.hover" : "transparent",
              }}
            >
              <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
                <Typography variant="caption" sx={{ fontFamily: "monospace", color: "text.secondary", minWidth: 22 }}>
                  #{idx + 1}
                </Typography>
                <Typography variant="body2" noWrap title={q.batch_id} sx={{ flex: 1, minWidth: 0 }}>
                  {q.display_name || q.batch_id}
                </Typography>
                <Typography variant="caption" sx={{ color: "text.secondary", whiteSpace: "nowrap" }}>
                  {t("videoGenerator.queue.videos", { done: q.completed_videos + q.failed_videos, total: q.total_videos })}
                  {q.failed_videos > 0 ? ` ${t("videoGenerator.queue.failed", { count: q.failed_videos })}` : ""}
                </Typography>
                <Chip
                  label={pausing ? t("videoGenerator.queue.pausing") : batchStatusLabel(q.status)}
                  size="small"
                  color={statusColor(q.status)}
                  sx={{ height: 20, fontSize: "0.7rem" }}
                />
                {pausable && (
                  <ToolIcon
                    title={q.status === "running" ? t("videoGenerator.queue.pauseRunning") : t("videoGenerator.queue.pause")}
                    onClick={() => handlePauseBatch(q.batch_id)}
                    testId={`batch-pause-${q.batch_id}`}
                  >
                    <PauseIcon fontSize="small" />
                  </ToolIcon>
                )}
                {resumable && (
                  <ToolIcon
                    title={pausing ? t("videoGenerator.queue.keepGoing") : t("videoGenerator.queue.resume")}
                    onClick={() => handleResumeBatch(q.batch_id)}
                    testId={`batch-resume-${q.batch_id}`}
                  >
                    <PlayIcon fontSize="small" />
                  </ToolIcon>
                )}
                {cancellable && (
                  <ToolIcon
                    title={q.status === "running" ? t("videoGenerator.queue.cancelRunning") : t("videoGenerator.queue.remove")}
                    onClick={() => confirmCancelBatch(q)}
                  >
                    <CloseIcon fontSize="small" />
                  </ToolIcon>
                )}
              </Stack>
              {q.status === "running" && (
                <LinearProgress variant="determinate" value={pct} sx={{ mt: 0.5, height: 3, borderRadius: 2 }} />
              )}
              {q.error && (
                <Typography variant="caption" color="error" sx={{ display: "block" }}>
                  {formatUiError(q.error)}
                </Typography>
              )}
            </Box>
          );
        })}
      </Stack>
    </Box>
  );
}

/** The open batch: its state and tools on the heading, live progress, its clips. */
function OpenBatch({
  batchStatus,
  confirmDeleteVideo,
  currentResults,
  handleAdjustRetry,
  handleApproveClip,
  handleCancelBatch,
  handleCombineFrames,
  handleDeleteBatch,
  handleDownloadBatch,
  handleRenameVideo,
  handleRerenderClip,
  handleRetryBatch,
  openResultPlayer,
  resultMenuActions,
  setConfirmAction,
}) {
  const { t } = useUiTranslation();
  const resultMenu = useContextMenu();
  // Live per-step progress for the clip rendering now. The batch bar moves only
  // when a whole clip finishes; this one is fed by the ComfyUI ws progress
  // bridge (process_type=video_render, process_id=item_id). One GPU renders one
  // clip at a time, so the freshest unfinished video_render is it (this batch's first).
  const { getProcessesByType, activeProcesses, getPreviewUrl } = useUnifiedProgress();
  const activeStep = useMemo(() => {
    if (!batchStatus || batchStatus.status !== "running") return null;
    const live = (getProcessesByType("video_render") || []).filter((p) =>
      !["complete", "end", "error", "cancelled"].includes(p.status)
    );
    if (!live.length) return null;
    const mine = live.filter((p) => p.additional_data?.batch_id === batchStatus.batch_id);
    const pool = mine.length ? mine : live;
    return pool.reduce((a, b) => (b.timestamp > a.timestamp ? b : a));
  }, [batchStatus, getProcessesByType, activeProcesses]);

  const name = batchStatus.display_name || batchStatus.metadata?.display_name || batchStatus.batch_id;
  const running = ["running", "pending", "queued"].includes(batchStatus.status);
  const finished = ["completed", "error", "cancelled"].includes(batchStatus.status);
  const failed = batchStatus.status === "error" || batchStatus.status === "cancelled";
  const pct = typeof batchStatus.progress_pct === "number"
    ? batchStatus.progress_pct
    : ((batchStatus.completed_videos || 0) / (batchStatus.total_videos || 1)) * 100;

  // At most half the card; progress and clips scroll under the heading.
  return (
    <Box sx={aboveListSectionSx} data-testid="video-open-batch">
      <Box sx={{ ...sectionHeadSx, flexWrap: "wrap" }}>
        <Typography variant="overline" noWrap title={t("videoGenerator.progress.batchId", { id: batchStatus.batch_id })} sx={{ ...sectionTitleSx, flex: "1 1 120px" }}>
          {name}
        </Typography>
        <Chip label={batchStatusLabel(batchStatus.status)} color={statusColor(batchStatus.status)} size="small" sx={{ height: 20, fontSize: "0.7rem" }} />
        {batchStatus.stage && (
          <Chip
            label={videoGenStageLabel(batchStatus.stage)}
            size="small"
            variant="outlined"
            color={batchStatus.stage === "gpu_wait" ? "warning" : "default"}
            sx={{ height: 20, fontSize: "0.7rem" }}
          />
        )}
        {batchStatus.status === "completed" && (
          <ToolIcon title={t("videoGenerator.menu.downloadAll")} onClick={() => handleDownloadBatch(batchStatus.batch_id)}>
            <DownloadIcon fontSize="small" />
          </ToolIcon>
        )}
        {finished && (
          <ToolIcon title={t("videoGenerator.menu.adjustRetry")} onClick={() => handleAdjustRetry(batchStatus.batch_id)}>
            <SettingsIcon fontSize="small" />
          </ToolIcon>
        )}
        {failed && (
          // A batch from before retry support kept no settings: the button
          // stays, disabled, and says why.
          <ToolIcon
            title={batchStatus.retry_data ? t("videoGenerator.progress.retryBatch") : t("videoGenerator.progress.noRetryData")}
            onClick={() => handleRetryBatch(batchStatus.batch_id)}
            disabled={!batchStatus.retry_data}
            color="primary"
          >
            <RefreshIcon fontSize="small" />
          </ToolIcon>
        )}
        {running && (
          <ToolIcon
            title={t("videoGenerator.progress.cancel")}
            color="warning"
            onClick={() => setConfirmAction({
              title: t("videoGenerator.confirm.cancelBatchTitle"),
              description: t("videoGenerator.confirm.cancelBatchText"),
              facts: [{ label: t("videoGenerator.confirm.batch"), value: name }],
              keeps: t("videoGenerator.confirm.cancelBatchKeeps"),
              confirmLabel: t("videoGenerator.confirm.cancelBatch"),
              run: () => handleCancelBatch(batchStatus.batch_id),
            })}
          >
            <CancelIcon fontSize="small" />
          </ToolIcon>
        )}
        {finished && (
          <ToolIcon
            title={t("videoGenerator.progress.delete")}
            onClick={() => setConfirmAction({
              title: t("videoGenerator.confirm.deleteBatchTitle", { name }),
              description: t("videoGenerator.confirm.deleteBatchText"),
              facts: [{ label: t("videoGenerator.confirm.videos"), value: String(batchStatus.completed_videos ?? batchStatus.total_videos ?? t("videoGenerator.confirm.all")) }],
              keeps: t("videoGenerator.confirm.deleteBatchKeeps"),
              confirmLabel: t("videoGenerator.confirm.deleteBatch"),
              run: () => handleDeleteBatch(batchStatus.batch_id),
            })}
          >
            <CloseIcon fontSize="small" />
          </ToolIcon>
        )}
      </Box>

      <Box sx={aboveListBodySx}>
      <Box sx={{ display: "flex", justifyContent: "space-between", mb: 0.5 }}>
        <Typography variant="caption" sx={{ color: "text.secondary" }}>
          {t("videoGenerator.progress.progress", { done: batchStatus.completed_videos || 0, total: batchStatus.total_videos || 0 })}
          {batchStatus.stage === "gpu_wait" ? ` — ${t("videoGenerator.progress.waitingForGpu")}` : ""}
        </Typography>
        <Typography variant="caption" sx={{ color: "text.secondary" }}>{Math.round(pct)}%</Typography>
      </Box>
      <LinearProgress variant="determinate" value={pct} sx={{ height: 4, borderRadius: 2, mb: 1 }} />

      {activeStep && (
        <Box sx={{ mb: 1 }}>
          <LiveLatentPreview src={getPreviewUrl(activeStep.job_id)} />
          <Box sx={{ display: "flex", justifyContent: "space-between", mb: 0.5 }}>
            <Typography variant="caption" sx={{ color: "text.secondary", textTransform: "capitalize" }}>
              {activeStep.message || t("videoGenerator.progress.rendering")}
            </Typography>
            <Typography variant="caption" sx={{ color: "text.secondary" }}>
              {activeStep.progress || 0}%
            </Typography>
          </Box>
          <LinearProgress variant="determinate" value={activeStep.progress || 0} color="secondary" sx={{ height: 3, borderRadius: 2 }} />
        </Box>
      )}

      <Grid container spacing={1}>
        {currentResults.map((res, idx) => {
          const videoUrl = res.video_path
            ? `${API_BASE}/batch-video/video/${batchStatus.batch_id}/${encodePathSegments(PathFromUrl(res.video_path))}`
            : null;
          const thumbUrl = res.thumbnail_path
            ? `${API_BASE}/batch-video/video/${batchStatus.batch_id}/${encodePathSegments(PathFromUrl(res.thumbnail_path))}`
            : null;
          const liveThumb = (!thumbUrl && activeStep && res.item_id === activeStep.job_id)
            ? getPreviewUrl(activeStep.job_id)
            : null;
          return (
            <Grid key={res.item_id} size={{ xs: 12, sm: 6 }}>
              <Card variant="outlined" sx={{ p: 0.75 }} onContextMenu={(e) => resultMenu.open(e, { res, idx, videoUrl })}>
                <Box
                  sx={{
                    position: "relative",
                    width: "100%",
                    aspectRatio: "16/9",
                    borderRadius: 1,
                    overflow: "hidden",
                    mb: 0.75,
                    bgcolor: "grey.900",
                    cursor: videoUrl ? "pointer" : "default",
                  }}
                  onClick={() => videoUrl && openResultPlayer(res, idx, videoUrl)}
                >
                  {thumbUrl || liveThumb ? (
                    <Box component="img" src={thumbUrl || liveThumb} alt={t("videoGenerator.results.thumbAlt")} sx={{ width: "100%", height: "100%", objectFit: "cover" }} />
                  ) : (
                    <Box sx={{ width: "100%", height: "100%", display: "flex", alignItems: "center", justifyContent: "center" }}>
                      <VideoIcon color="action" sx={{ fontSize: 40 }} />
                    </Box>
                  )}
                  {videoUrl && (
                    <Box sx={{
                      position: "absolute", inset: 0,
                      display: "flex", alignItems: "center", justifyContent: "center",
                      bgcolor: "rgba(0,0,0,0.3)", opacity: 0, transition: "opacity 0.2s",
                      "&:hover": { opacity: 1 },
                    }}>
                      <PlayIcon sx={{ fontSize: 48, color: "white" }} />
                    </Box>
                  )}
                </Box>
                <Stack direction="row" spacing={0.5} useFlexGap sx={{ alignItems: "center", flexWrap: "wrap" }}>
                  {/* A held clip is not "Ready": its pill says it waits for a person. */}
                  {res.review?.state !== "needs_review" && (
                    <Chip
                      label={res.success ? t("videoGenerator.results.ready") : t("videoGenerator.results.error")}
                      color={res.success ? "success" : "error"}
                      size="small"
                    />
                  )}
                  {res.success && <ReviewStatePill review={res.review} />}
                  {res.frame_paths?.length > 1 && <Chip label={`${res.frame_paths.length}f`} size="small" variant="outlined" />}
                  <VlmReviewPill review={res.metadata?.quality?.vlm_review} />
                  <KeyframeMatchPill quality={res.metadata?.quality} />
                  <ColourMatchPill quality={res.metadata?.quality} />
                  <QualityFlagsPill quality={res.metadata?.quality} />
                  <LipSyncPill record={res.metadata?.lip_sync} />
                  <CinemaNote cinema={res.metadata?.cinema} />
                  <Box sx={{ flex: 1 }} />
                  <BetterRenderButtons result={res} onRender={(better) => handleRerenderClip(batchStatus.batch_id, res.item_id, { better })} />
                  {videoUrl && (
                    <ToolIcon title={t("videoGenerator.menu.play")} onClick={() => openResultPlayer(res, idx, videoUrl)}>
                      <PlayIcon fontSize="small" />
                    </ToolIcon>
                  )}
                  {videoUrl && (
                    <ToolIcon title={t("videoGenerator.menu.openInNewTab")} onClick={() => window.open(videoUrl, "_blank")}>
                      <OpenInNewIcon fontSize="small" />
                    </ToolIcon>
                  )}
                  {res.video_path && (
                    <>
                      <ToolIcon title={t("videoGenerator.menu.rename")} onClick={() => handleRenameVideo(batchStatus.batch_id, PathFromUrl(res.video_path))}>
                        <RenameIcon fontSize="small" />
                      </ToolIcon>
                      <ToolIcon title={t("videoGenerator.menu.deleteVideo")} onClick={() => confirmDeleteVideo(batchStatus.batch_id, res)}>
                        <CloseIcon fontSize="small" />
                      </ToolIcon>
                    </>
                  )}
                  {!res.video_path && res.frame_paths?.length > 0 && (
                    <Button size="small" onClick={() => handleCombineFrames(batchStatus.batch_id, res.item_id)}>
                      {t("videoGenerator.menu.combineFrames")}
                    </Button>
                  )}
                </Stack>
                {!res.success && <RenderFailureNote failure={res.failure} error={res.error} />}
                {!res.success && ["pending", "queued", "running"].includes(batchStatus?.status) && (
                  <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 0.5 }}>
                    {t("videoGenerator.results.batchContinues")}
                  </Typography>
                )}
                {res.success && (
                  <ClipReviewHold
                    review={res.review}
                    onApprove={() => handleApproveClip(batchStatus.batch_id, res.item_id)}
                    onRerender={() => handleRerenderClip(batchStatus.batch_id, res.item_id)}
                  />
                )}
              </Card>
            </Grid>
          );
        })}
      </Grid>
      </Box>
      <EntityContextMenu
        anchorPosition={resultMenu.anchorPosition}
        onClose={resultMenu.close}
        actions={resultMenu.isOpen ? resultMenuActions(resultMenu.payload) : []}
      />
    </Box>
  );
}

function VideoLibraryCard({
  batchMenuActions,
  batches,
  batchStatus,
  confirmCancelBatch,
  confirmDeleteVideo,
  currentResults,
  handleAdjustRetry,
  handleApproveClip,
  handleCancelBatch,
  handleClearCompletedQueue,
  handleCombineFrames,
  handleDeleteBatch,
  handleDownloadBatch,
  handlePauseBatch,
  handleRenameVideo,
  handleRerenderClip,
  handleResumeBatch,
  handleRetryBatch,
  openBatch,
  openResultPlayer,
  queue,
  requestDeleteBatch,
  resultMenuActions,
  setConfirmAction,
}) {
  const { t } = useUiTranslation();
  const batchMenu = useContextMenu();
  return (
    <Box sx={{ p: 1.5, display: "flex", flexDirection: "column", gap: 2, flex: 1, minHeight: 0 }}>
      {queue.length > 0 && (
        <QueueStrip
          queue={queue}
          confirmCancelBatch={confirmCancelBatch}
          handleClearCompletedQueue={handleClearCompletedQueue}
          handlePauseBatch={handlePauseBatch}
          handleResumeBatch={handleResumeBatch}
        />
      )}
      {batchStatus && (
        <OpenBatch
          batchStatus={batchStatus}
          confirmDeleteVideo={confirmDeleteVideo}
          currentResults={currentResults}
          handleAdjustRetry={handleAdjustRetry}
          handleApproveClip={handleApproveClip}
          handleCancelBatch={handleCancelBatch}
          handleCombineFrames={handleCombineFrames}
          handleDeleteBatch={handleDeleteBatch}
          handleDownloadBatch={handleDownloadBatch}
          handleRenameVideo={handleRenameVideo}
          handleRerenderClip={handleRerenderClip}
          handleRetryBatch={handleRetryBatch}
          openResultPlayer={openResultPlayer}
          resultMenuActions={resultMenuActions}
          setConfirmAction={setConfirmAction}
        />
      )}
      {/* The library. Only this list scrolls; it reloads itself as batches finish
          or are queued, so there is no refresh button. BatchLibraryGrid draws
          more cards as its end comes into view. */}
      <Box sx={{ display: "flex", flexDirection: "column", flex: 1, minHeight: 200 }}>
        <Box sx={sectionHeadSx}>
          <Typography variant="overline" noWrap sx={{ ...sectionTitleSx, flex: 1 }}>
            {t("videoGenerator.library.title")}
          </Typography>
        </Box>
        {/* Top padding: the scroll area would clip the first row's hover lift. */}
        <ResultsList sx={{ pt: 0.75 }}>
          <BatchLibraryGrid
            batches={batches}
            onOpen={openBatch}
            onOpenMenu={batchMenu.open}
            onDelete={requestDeleteBatch}
            statusLabel={batchStatusLabel}
          />
          {batches.length === 0 && (
            <Box sx={{ textAlign: "center", py: 4 }}>
              <VideoIcon sx={{ fontSize: 48, color: "text.disabled", mb: 1 }} />
              <Typography variant="body2" sx={{ color: "text.secondary" }}>
                {t("videoGenerator.library.empty")}
              </Typography>
            </Box>
          )}
        </ResultsList>
        <EntityContextMenu
          anchorPosition={batchMenu.anchorPosition}
          onClose={batchMenu.close}
          actions={batchMenu.isOpen ? batchMenuActions(batchMenu.payload) : []}
        />
      </Box>
    </Box>
  );
}

export default memo(VideoLibraryCard);
