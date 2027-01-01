// VarkVid's finished videos: the one being watched on top, the rest as a list
// under it, and the render in progress while there is one.

import React from "react";
import PropTypes from "prop-types";
import {
  Box,
  Button,
  LinearProgress,
  Stack,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  Typography,
} from "@mui/material";
import {
  Download as DownloadIcon,
  EditNote as PlanIcon,
  Inventory2Outlined as PackageIcon,
  MovieFilter as ShotcutIcon,
  Subtitles as CaptionsIcon,
  VideoLibraryOutlined as EmptyIcon,
} from "@mui/icons-material";
import { runPackageUrl } from "../../api/varkvidService";
import EmptyState from "../common/EmptyState";
import { formatDateTime } from "../../i18n";
import { stageText } from "./shared";

const actionSx = { textTransform: "none", minWidth: 0, px: 1 };
const madeOn = (run) => formatDateTime(run.created * 1000, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

// Wide first, whatever order the server lists a run's shapes in.
const shapesOf = (run) => ["wide", "tall"].filter((name) => run.shapes[name]);

const VideosCard = ({ runs, selectedId, shape, onSelect, onShape, rendering, progress, stopping, onStop, canShotcut, onShotcut, onOpenPlan, t }) => {
  const run = runs.find((r) => r.id === selectedId) || runs[0];
  const shapes = run ? shapesOf(run) : [];
  const showing = shapes.includes(shape) ? shape : shapes[0];
  const info = run?.shapes[showing];
  const waiting = progress?.code === "waiting";
  return (
    <Box sx={{ p: 1.5, display: "flex", flexDirection: "column", gap: 1.25, flex: 1, minHeight: 0 }}>
      {rendering && (
        <Box sx={{ flexShrink: 0 }}>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center", justifyContent: "space-between" }}>
            <Typography variant="caption" noWrap sx={{ color: "text.secondary", minWidth: 0 }}>
              {stopping ? t("varkvid.stopping") : stageText(progress, t)}
              {!stopping && !waiting && progress?.share > 0 && ` · ${Math.round(progress.share * 100)}%`}
            </Typography>
            <Button size="small" onClick={onStop} disabled={stopping} sx={actionSx}>{t("varkvid.stop")}</Button>
          </Stack>
          <LinearProgress
            variant={progress?.share > 0 && !waiting && !stopping ? "determinate" : "indeterminate"}
            value={Math.round((progress?.share || 0) * 100)}
            aria-label={t("varkvid.rendering")}
          />
        </Box>
      )}
      {!run ? (
        <Box sx={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center" }}>
          <EmptyState icon={<EmptyIcon />} title={t("varkvid.run.emptyTitle")} description={t("varkvid.run.emptyText")} />
        </Box>
      ) : (
        <>
          {/* A wide video takes its own height and leaves the rest to the list; a tall one takes what the list leaves. */}
          <Box
            sx={{
              ...(showing === "tall" ? { flex: "1 1 0", minHeight: 180 } : { width: "100%", aspectRatio: "16 / 9", flex: "0 1 auto", minHeight: 120 }),
              borderRadius: 1,
              overflow: "hidden",
              bgcolor: "black",
              display: "flex",
            }}
          >
            <Box
              component="video"
              key={info.video}
              controls
              preload="metadata"
              poster={info.poster}
              src={info.video}
              sx={{ width: "100%", height: "100%", objectFit: "contain", display: "block" }}
            />
          </Box>
          <Box sx={{ flexShrink: 0 }}>
            <Typography variant="subtitle2" noWrap sx={{ fontWeight: 700 }}>{run.title}</Typography>
            {run.summary && (
              <Typography
                variant="caption"
                sx={{ color: "text.secondary", display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical", overflow: "hidden" }}
              >
                {run.summary}
              </Typography>
            )}
            <Stack direction="row" spacing={0.5} useFlexGap sx={{ flexWrap: "wrap", alignItems: "center", mt: 0.5 }}>
              {shapes.length > 1 && (
                <ToggleButtonGroup size="small" exclusive value={showing} onChange={(_e, value) => value && onShape(value)} sx={{ mr: 0.5 }}>
                  {shapes.map((name) => (
                    <ToggleButton key={name} value={name} sx={{ textTransform: "none", py: 0.1, px: 1, fontSize: "0.75rem" }}>
                      {t(`varkvid.shapes.${name}`)}
                    </ToggleButton>
                  ))}
                </ToggleButtonGroup>
              )}
              <Button size="small" sx={actionSx} startIcon={<DownloadIcon />} href={`${info.video}?download=1`}>
                {t("varkvid.run.video")}
              </Button>
              <Button size="small" sx={actionSx} startIcon={<CaptionsIcon />} href={`${info.captions}?download=1`}>
                {t("varkvid.run.captions")}
              </Button>
              {canShotcut && (
                <Tooltip title={t("varkvid.run.shotcutHelp")}>
                  <Button size="small" sx={actionSx} startIcon={<ShotcutIcon />} onClick={() => onShotcut(run.id, showing)}>
                    {t("varkvid.run.shotcut")}
                  </Button>
                </Tooltip>
              )}
              {run.plan?.shots && (
                <Button size="small" sx={actionSx} startIcon={<PlanIcon />} onClick={() => onOpenPlan(run)}>
                  {t("varkvid.run.openPlan")}
                </Button>
              )}
              {run.plan?.shots && (
                <Tooltip describeChild title={t("varkvid.package.saveHelp")}>
                  <Button size="small" sx={actionSx} startIcon={<PackageIcon />} href={runPackageUrl(run.id)}>
                    {t("varkvid.package.save")}
                  </Button>
                </Tooltip>
              )}
            </Stack>
          </Box>
          {runs.length > 1 && (
            <Box
              sx={{
                ...(showing === "tall" ? { flex: "0 1 auto", maxHeight: "30%" } : { flex: "1 1 0" }),
                minHeight: 56,
                overflowY: "auto",
                borderTop: 1,
                borderColor: "divider",
                pt: 0.75,
              }}
            >
              {runs.map((item) => {
                const listed = shapesOf(item);
                return (
                  <Box
                    key={item.id}
                    role="button"
                    tabIndex={0}
                    aria-pressed={item.id === run.id}
                    onClick={() => onSelect(item.id)}
                    onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), onSelect(item.id))}
                    sx={{
                      display: "flex",
                      alignItems: "center",
                      gap: 1,
                      p: 0.5,
                      borderRadius: 1,
                      cursor: "pointer",
                      bgcolor: item.id === run.id ? "action.selected" : "transparent",
                      "&:hover": { bgcolor: item.id === run.id ? "action.selected" : "action.hover" },
                    }}
                  >
                    <Box
                      component="img"
                      src={item.shapes[listed[0]].poster}
                      alt=""
                      loading="lazy"
                      sx={{ width: 64, height: 36, objectFit: "contain", bgcolor: "black", borderRadius: 0.5, flexShrink: 0 }}
                    />
                    <Box sx={{ minWidth: 0 }}>
                      <Typography variant="body2" noWrap>{item.title}</Typography>
                      <Typography variant="caption" noWrap sx={{ color: "text.secondary", display: "block" }}>
                        {madeOn(item)} · {listed.map((name) => t(`varkvid.shapes.${name}`)).join(", ")}
                      </Typography>
                    </Box>
                  </Box>
                );
              })}
            </Box>
          )}
        </>
      )}
    </Box>
  );
};

VideosCard.propTypes = {
  runs: PropTypes.array.isRequired,
  selectedId: PropTypes.string,
  shape: PropTypes.string,
  onSelect: PropTypes.func.isRequired,
  onShape: PropTypes.func.isRequired,
  rendering: PropTypes.bool,
  progress: PropTypes.object,
  stopping: PropTypes.bool,
  onStop: PropTypes.func.isRequired,
  canShotcut: PropTypes.bool,
  onShotcut: PropTypes.func.isRequired,
  onOpenPlan: PropTypes.func.isRequired,
  t: PropTypes.func.isRequired,
};

export default VideosCard;
