// A VarkVid started from chat (generate_varkvid, render_varkvid, revise_varkvid):
// follows the job, then shows the plan kept as a run, a picture of every shot
// above the shot list, with Render and Edit in VarkVid, or the finished video.
// The tool result's `card` names the job and the run; the run outlives the job,
// so the card still shows after a reload or a restart.
import React, { useEffect, useState } from "react";
import PropTypes from "prop-types";
import { useNavigate } from "react-router-dom";
import { Alert, Box, Button, LinearProgress, Stack, Typography } from "@mui/material";
import { Edit as EditIcon, PlayArrow as PlayIcon } from "@mui/icons-material";
import { getJob, getProgress, getRun, renderRun, sheetUrl } from "../../api/varkvidService";
import { guardedMediaSrc } from "../../utils/assetGuard";
import { minutes, shotLine, stageText } from "../varkvid/shared";
import { useUiTranslation } from "../../i18n";

const POLL_WAIT_S = 3;

const VarkVidPlanCard = ({ card }) => {
  const { t } = useUiTranslation();
  const navigate = useNavigate();
  // The job being followed; Render replaces it with the render's.
  const [job, setJob] = useState({ jobId: card.job_id, progressKey: card.progress_key, runId: card.run_id });
  const [phase, setPhase] = useState("working"); // working | plan | done | failed
  const [run, setRun] = useState(null);
  const [progress, setProgress] = useState(null);
  const [error, setError] = useState("");
  const [starting, setStarting] = useState(false);
  // A run the server cannot draw a sheet for shows its shot list alone.
  const [sheetFailed, setSheetFailed] = useState(false);
  // A follow that ended on a network error (not a run that is gone) can be tried again.
  const [canRetry, setCanRetry] = useState(false);

  useEffect(() => {
    let alive = true;
    const showRun = async (failure) => {
      try {
        const res = await getRun(job.runId);
        if (!alive) return;
        const info = res.data;
        setRun(info);
        if (Object.keys(info?.shapes || {}).length) setPhase("done");
        else if (failure) {
          setError(failure);
          setPhase(info?.plan?.shots ? "plan" : "failed");
        } else setPhase(info?.plan?.shots ? "plan" : "failed");
      } catch (err) {
        if (!alive) return;
        setError(failure || (err.status === 404 ? t("varkvid.chatCard.gone") : err.message));
        setCanRetry(err.status !== 404);
        setPhase("failed");
      }
    };
    const follow = async () => {
      // A new job (Render, or Retry) starts clean: the last job's stage, error and
      // sheet state belong to that job, not this one.
      setPhase("working");
      setProgress(null);
      setError("");
      setCanRetry(false);
      setSheetFailed(false);
      while (alive) {
        let snapshot;
        try {
          snapshot = (await getJob(job.jobId, POLL_WAIT_S)).data;
        } catch (err) {
          // A job from before a restart is gone; the run on disk still says what became of it.
          if (alive) await showRun(err.status === 404 ? "" : err.message);
          return;
        }
        if (!alive) return;
        if (job.progressKey) {
          try {
            setProgress((await getProgress(job.progressKey)).data);
          } catch {
            // The stage line is a convenience; the job carries on.
          }
        }
        if (snapshot.status === "done" || snapshot.status === "failed") {
          const result = snapshot.result || {};
          await showRun(result.success ? "" : result.error || t("varkvid.failed"));
          return;
        }
      }
    };
    follow();
    return () => {
      alive = false;
    };
  }, [job, t]);

  const render = async () => {
    setStarting(true);
    setError("");
    try {
      const res = await renderRun(job.runId, {});
      setJob({ jobId: res.data.job_id, progressKey: res.data.progress_key, runId: res.data.run_id });
    } catch (err) {
      setError(err.message);
    } finally {
      setStarting(false);
    }
  };

  // The same job is followed again; a new object re-runs the effect.
  const retry = () => setJob((current) => ({ ...current }));

  const plan = run?.plan;
  const shapes = Object.entries(run?.shapes || {});
  const video = shapes[0]?.[1];
  const openPage = () => navigate(`/varkvid?run=${encodeURIComponent(job.runId)}`);

  return (
    <Box data-testid="varkvid-plan-card" sx={{ mt: 1, p: 1.25, border: 1, borderColor: "divider", borderRadius: 1 }}>
      {phase === "working" && (
        <Box>
          <Typography variant="caption" sx={{ color: "text.secondary" }}>
            {progress?.stage ? stageText(progress, t) : t("varkvid.planning")}
            {progress?.share > 0 && progress.code !== "planning" ? ` · ${Math.round(progress.share * 100)}%` : ""}
          </Typography>
          <LinearProgress
            variant={progress?.share > 0 ? "determinate" : "indeterminate"}
            value={Math.round((progress?.share || 0) * 100)}
            aria-label={t("varkvid.rendering")}
            sx={{ mt: 0.5 }}
          />
        </Box>
      )}

      {error && (
        <Alert
          severity="error"
          sx={{ py: 0, mb: 1 }}
          action={phase === "failed" && canRetry ? (
            <Button color="inherit" size="small" onClick={retry} sx={{ textTransform: "none" }}>
              {t("common.retry")}
            </Button>
          ) : undefined}
        >
          {error}
        </Alert>
      )}

      {plan && phase !== "working" && (
        <Stack spacing={0.75}>
          <Box>
            <Typography variant="subtitle2" sx={{ fontWeight: 600 }}>{plan.title}</Typography>
            <Typography variant="caption" sx={{ color: "text.secondary" }}>
              {t("varkvid.plan.shots", { count: plan.shots.length })}
              {" · "}
              {t("varkvid.plan.spoken", { time: minutes(plan.estimated_seconds || 0) })}
            </Typography>
          </Box>
          {phase === "done" && video ? (
            <Box
              component="video"
              controls
              preload="metadata"
              src={guardedMediaSrc(video.video)}
              poster={video.poster ? guardedMediaSrc(video.poster) : undefined}
              sx={{ width: "100%", maxHeight: 320, borderRadius: 1, bgcolor: "black" }}
            />
          ) : (
            <>
              {phase === "plan" && !sheetFailed && (
                <Box
                  component="a"
                  href={guardedMediaSrc(sheetUrl(job.runId))}
                  target="_blank"
                  rel="noopener noreferrer"
                  sx={{ display: "block", lineHeight: 0 }}
                >
                  <Box
                    component="img"
                    loading="lazy"
                    src={guardedMediaSrc(sheetUrl(job.runId))}
                    alt={t("varkvid.chatCard.sheetAlt", { count: plan.shots.length })}
                    onError={() => setSheetFailed(true)}
                    sx={{ width: "100%", maxHeight: 420, objectFit: "contain", borderRadius: 1, bgcolor: "black" }}
                  />
                </Box>
              )}
              <Box component="ol" sx={{ m: 0, pl: 2.5, maxHeight: 260, overflowY: "auto" }}>
                {plan.shots.map((shot, index) => (
                  <Typography component="li" variant="body2" key={index} sx={{ mb: 0.5 }}>
                    <Box component="span" sx={{ fontWeight: 600 }}>
                      {shotLine(shot) || t(`varkvid.layouts.${shot.template}`, { defaultValue: shot.template })}
                    </Box>
                    {shot.narration ? (
                      <Box component="span" sx={{ color: "text.secondary" }}>{` · ${shot.narration}`}</Box>
                    ) : null}
                  </Typography>
                ))}
              </Box>
            </>
          )}
          <Stack direction="row" spacing={1} sx={{ justifyContent: "flex-end" }}>
            {phase === "plan" && (
              <Button
                size="small"
                variant="contained"
                startIcon={<PlayIcon />}
                disabled={starting}
                onClick={render}
                sx={{ textTransform: "none" }}
              >
                {t("varkvid.chatCard.render")}
              </Button>
            )}
            <Button size="small" startIcon={<EditIcon />} onClick={openPage} sx={{ textTransform: "none" }}>
              {t(phase === "done" ? "varkvid.chatCard.open" : "varkvid.chatCard.edit")}
            </Button>
          </Stack>
        </Stack>
      )}
    </Box>
  );
};

VarkVidPlanCard.propTypes = {
  card: PropTypes.shape({
    kind: PropTypes.string,
    job_id: PropTypes.string.isRequired,
    run_id: PropTypes.string.isRequired,
    progress_key: PropTypes.string,
    review: PropTypes.bool,
  }).isRequired,
};

export default VarkVidPlanCard;
