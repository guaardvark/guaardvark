// The Art Director on the Cut card. "Arrange for me" has the video editor
// service watch the listed clips and arrange them to the song; the answer is
// kept with the cut (`cut.directed`) and shown here with the director's notes
// on each clip. While an arrangement belongs to the cut as it stands, "Make
// the video" on the card renders that arrangement. Changing the clips, their
// trims, the song, the recipe or the scan makes it stale, and the card goes
// back to the listed order.
import React, { useEffect, useRef, useState } from "react";
import {
  Alert,
  Box,
  Button,
  FormControl,
  IconButton,
  InputLabel,
  LinearProgress,
  MenuItem,
  Select,
  Stack,
  Tooltip,
  Typography,
} from "@mui/material";
import CloseIcon from "@mui/icons-material/Close";
import EditNoteIcon from "@mui/icons-material/EditNote";
import ArrangementPreview from "./ArrangementPreview";
import DirectorsNotesPanel from "./DirectorsNotesPanel";
import ScanModeSelector from "./ScanModeSelector";
import GpuGateBanner from "../common/GpuGateBanner";
import useJobsGate from "../../hooks/useJobsGate";
import { usePlanJob } from "./usePlanJob";
import {
  ensureVideoEditorService,
  getClipHash,
  getVideoEditorErrorMessage,
  listStyleRecipes,
  renderArrangement,
  rescanClip,
} from "../../api/videoEditorService";
import { offerNetworkAccess } from "../../api/networkAccess";
import { clipKeys } from "./cutClips";
import { useUiTranslation } from "../../i18n";

const RECIPE = "Default";
const SCAN = "both-and";

/** The part of the cut an arrangement is made from; one made from another is stale. */
export const directedKey = (cut) => JSON.stringify([
  (cut.clips || []).map((clip) => [clip.id, clip.trim || null]),
  cut.song?.id || null,
  cut.recipe || RECIPE,
  cut.scanMode || SCAN,
]);

/** The arrangement that belongs to the cut as it stands, or null. */
export const directedFor = (cut) =>
  (cut.source !== "take" && cut.directed?.result && cut.directed.key === directedKey(cut) ? cut.directed : null);

/** What the Art Director is asked: the listed clips with their trims, the song, and the notes so far. */
export const planRequest = (cut, seed = Math.floor(Math.random() * 1_000_000), keys = clipKeys(cut.clips)) => ({
  bin_clips: cut.clips.map((clip, i) => ({ clip_id: keys[i], document_id: clip.id, name: clip.filename })),
  song_document_id: cut.song.id,
  scan_mode: cut.scanMode || SCAN,
  style_recipe_name: cut.recipe || RECIPE,
  seed,
  clip_overrides: cut.notes || {},
  clip_limits: Object.fromEntries(cut.clips.map((clip, i) => [keys[i], clip.trim]).filter(([, trim]) => trim)),
});

const notesKey = (cut) => JSON.stringify(cut.notes || {});

// The beat list is only needed while arranging; the rest is what the card shows and renders.
const kept = (result) => ({ ...result, song: result.song ? { ...result.song, beat_times: undefined } : result.song });

const errorText = (e) => e?.videoEditorMessage || getVideoEditorErrorMessage(e, e?.message || String(e));

/**
 * @param {object} cut       the cut on the card
 * @param {function} setCut  writes the cut
 * @param {object} cutNow    ref to the newest cut
 */
export function useCutDirector({ cut, setCut, cutNow }) {
  const planJob = usePlanJob();
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState(null);
  // The key of the cut the running arrangement was asked for.
  const asked = useRef(null);
  const directed = directedFor(cut);

  const arrangeNow = useRef(null);
  const arrange = async () => {
    setError(null);
    try {
      await ensureVideoEditorService(() => setStarting(true));
    } catch (e) {
      if (!offerNetworkAccess(e, () => arrangeNow.current())) setError(errorText(e));
      return;
    } finally {
      setStarting(false);
    }
    asked.current = { key: directedKey(cutNow.current), notes: notesKey(cutNow.current) };
    planJob.start(planRequest(cutNow.current));
  };
  arrangeNow.current = arrange;

  // The finished arrangement is kept with the cut it was asked for.
  const { result, job, status } = planJob;
  useEffect(() => {
    if (status !== "done" || !result || !asked.current) return;
    const was = asked.current;
    asked.current = null;
    if (directedKey(cutNow.current) !== was.key) {
      setError("changed");
      return;
    }
    setCut({ ...cutNow.current, directed: { key: was.key, job: job?.id || String(Date.now()), notes: was.notes, result: kept(result) } });
  }, [status, result, job, cutNow, setCut]);

  /** Render the arrangement; answers { doc, mlt } with the library's entry for the video. */
  const render = async (name) => {
    await ensureVideoEditorService();
    const res = await renderArrangement({
      arrangement: directed.result.arrangement,
      song_document_id: cut.song.id,
      song_duration_seconds: directed.result.song?.duration_seconds,
      audio_volume: cut.song.volume ?? 1,
      frame: "source",
      name,
      subfolder: "Cuts",
    });
    const doc = (res.documents || []).find((entry) => /\.mp4$/i.test(entry?.filename || ""));
    return { doc: doc ? { id: doc.id, filename: doc.filename } : null, mlt: res.mlt_path || null, video: res.rendered_mp4 || null };
  };

  return {
    directed,
    arrange,
    render,
    starting,
    planning: planJob.planning,
    progress: planJob.progress,
    stage: planJob.stageLabel,
    error: error || planJob.error,
    clearError: () => setError(null),
    notesChanged: Boolean(directed) && notesKey(cut) !== directed.notes,
  };
}

const CutDirector = ({ cut, change, director, disabled, onQuickRender }) => {
  const { t } = useUiTranslation();
  const { gpuBlocked, blockReason, blockDetail } = useJobsGate();
  const [recipes, setRecipes] = useState([]);
  const [open, setOpen] = useState(null); // the clip whose notes are open: { key, id }
  const [hashes, setHashes] = useState({});
  const [rescanning, setRescanning] = useState(null);
  const [noteError, setNoteError] = useState(null);
  const { directed } = director;

  useEffect(() => {
    let cancelled = false;
    // A stopped service has no list to give; the recipe in use is still offered.
    listStyleRecipes().then((found) => { if (!cancelled) setRecipes(found); }).catch(() => {});
    return () => { cancelled = true; };
  }, [directed?.job]);

  useEffect(() => {
    const id = open?.id;
    if (id == null || hashes[id] !== undefined) return;
    getClipHash({ document_id: id })
      .then((hash) => setHashes((prev) => ({ ...prev, [id]: hash || null })))
      .catch(() => setHashes((prev) => ({ ...prev, [id]: null })));
  }, [open, hashes]);

  const recipe = cut.recipe || RECIPE;
  const recipeNames = [...new Set([...recipes.map((entry) => entry.name), recipe, RECIPE])];
  const working = director.starting || director.planning;
  const ready = cut.clips.length > 0 && Boolean(cut.song);
  const keys = clipKeys(cut.clips);
  const names = Object.fromEntries(cut.clips.map((clip, i) => [keys[i], clip.filename]));
  const analyses = directed?.result?.clip_analyses || [];
  const used = new Set((directed?.result?.arrangement?.clips || []).map((placed) => placed.clip_id));
  const unused = cut.clips.filter((_clip, i) => !used.has(keys[i]));

  const override = (clipId, patch) => change({ notes: { ...(cut.notes || {}), [clipId]: { ...(cut.notes?.[clipId] || {}), ...patch } } });

  // A fresh reading of one clip replaces the stored one and the notes written over it.
  const reanalyze = async (clip, clipId) => {
    setRescanning(clipId);
    setNoteError(null);
    try {
      await ensureVideoEditorService();
      const res = await rescanClip({ document_id: clip.id, style_recipe_name: recipe });
      const notes = { ...(cut.notes || {}) };
      delete notes[clipId];
      change({
        notes,
        directed: {
          ...directed,
          result: {
            ...directed.result,
            clip_analyses: analyses.map((analysis) => (analysis.clip_id === clipId ? { ...analysis, ...res.analysis, clip_id: clipId, cached: false } : analysis)),
          },
        },
      });
      setHashes((prev) => ({ ...prev, [clip.id]: undefined }));
    } catch (e) {
      setNoteError(errorText(e));
    } finally {
      setRescanning(null);
    }
  };

  return (
    <Box data-testid="cut-director">
      <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap", rowGap: 1, alignItems: "center" }}>
        <Tooltip title={ready ? t("videoEditor.tools.cut.arrangeHelp") : t("videoEditor.tools.cut.arrangeNeedsSong")}>
          <span>
            <Button size="small" variant="outlined" disabled={!ready || working || disabled || gpuBlocked} onClick={director.arrange} sx={{ textTransform: "none" }}>
              {t(directed ? "videoEditor.tools.cut.arrangeAgain" : "videoEditor.tools.cut.arrange")}
            </Button>
          </span>
        </Tooltip>
        <Tooltip title={ready ? t("videoEditor.tools.cut.quickRenderHelp") : t("videoEditor.tools.cut.arrangeNeedsSong")}>
          <span>
            <Button size="small" variant="outlined" disabled={!ready || working || disabled || gpuBlocked} onClick={onQuickRender} sx={{ textTransform: "none" }} data-testid="cut-quick-render">
              {t("videoEditor.tools.cut.quickRender")}
            </Button>
          </span>
        </Tooltip>
        <FormControl size="small" sx={{ minWidth: 140 }}>
          <InputLabel id="cut-recipe-label">{t("videoEditor.options.styleRecipe")}</InputLabel>
          <Select labelId="cut-recipe-label" label={t("videoEditor.options.styleRecipe")} value={recipe} disabled={working}
            onChange={(e) => change({ recipe: e.target.value })}>
            {recipeNames.map((name) => <MenuItem key={name} value={name}>{name}</MenuItem>)}
          </Select>
        </FormControl>
      </Stack>
      {!ready && (
        <Typography variant="caption" sx={{ display: "block", mt: 0.5, opacity: 0.7 }}>{t("videoEditor.tools.cut.arrangeNeedsSong")}</Typography>
      )}
      {ready && (
        <Box sx={{ mt: 0.75 }}>
          <ScanModeSelector value={cut.scanMode || SCAN} onChange={(scanMode) => change({ scanMode })} disabled={working} />
        </Box>
      )}
      {ready && <GpuGateBanner gpuBlocked={gpuBlocked} blockReason={blockReason} blockDetail={blockDetail} />}

      {working && (
        <Box sx={{ mt: 0.75 }}>
          <Typography variant="caption" sx={{ opacity: 0.8 }}>
            {director.starting ? t("videoEditor.tools.cut.editorStarting") : director.stage}
          </Typography>
          <LinearProgress variant={director.planning && director.progress ? "determinate" : "indeterminate"} value={(director.progress || 0) * 100} />
        </Box>
      )}
      {director.error && !working && (
        <Alert severity={director.error === "changed" ? "info" : "error"} onClose={director.clearError} sx={{ mt: 0.75 }}>
          {director.error === "changed" ? t("videoEditor.tools.cut.arrangeChanged") : director.error}
        </Alert>
      )}

      {directed && (
        <Box sx={{ mt: 1, p: 1, border: 1, borderColor: "divider", borderRadius: 1 }}>
          <Box sx={{ display: "flex", alignItems: "center", gap: 0.5, mb: 0.5 }}>
            <Typography variant="subtitle2" sx={{ flex: 1 }}>{t("videoEditor.tools.cut.arrangement")}</Typography>
            <Tooltip title={t("videoEditor.tools.cut.dropArrangement")}>
              <IconButton size="small" aria-label={t("videoEditor.tools.cut.dropArrangement")} onClick={() => change({ directed: undefined })}>
                <CloseIcon fontSize="inherit" />
              </IconButton>
            </Tooltip>
          </Box>
          <Typography variant="caption" sx={{ display: "block", opacity: 0.7, mb: 0.5 }}>{t("videoEditor.tools.cut.arrangementHelp")}</Typography>
          {(directed.result.warnings || []).map((warning) => (
            <Alert key={warning} severity="warning" sx={{ mb: 0.5, py: 0 }}>{warning}</Alert>
          ))}
          {director.notesChanged && <Alert severity="info" sx={{ mb: 0.5, py: 0 }}>{t("videoEditor.tools.cut.notesChanged")}</Alert>}
          {/* An arrangement that placed nothing has only its warnings to show. */}
          {used.size > 0 && <ArrangementPreview arrangement={directed.result.arrangement} names={names} />}
          {used.size > 0 && unused.length > 0 && (
            <Typography variant="caption" sx={{ display: "block", mt: 0.5, opacity: 0.7 }}>
              {t("videoEditor.tools.cut.arrangeUnused", { count: unused.length, names: unused.map((clip) => clip.filename).join(", "), parts: directed.result.arrangement.clips.length })}
            </Typography>
          )}

          <Typography variant="subtitle2" sx={{ mt: 1 }}>{t("videoEditor.notes.title")}</Typography>
          {noteError && <Alert severity="error" onClose={() => setNoteError(null)} sx={{ my: 0.5, py: 0 }}>{noteError}</Alert>}
          {cut.clips.map((clip, i) => {
            const clipId = keys[i];
            const base = analyses.find((analysis) => analysis.clip_id === clipId);
            if (!base) return null;
            const read = { ...base, ...(cut.notes?.[clipId] || {}) };
            return (
              <React.Fragment key={clipId}>
                <Box sx={{ display: "flex", alignItems: "center", gap: 0.5, py: 0.25 }}>
                  <Typography variant="body2" noWrap title={clip.filename} sx={{ flex: 1, minWidth: 0 }}>{clip.filename}</Typography>
                  <Typography variant="caption" noWrap sx={{ opacity: 0.7 }}>
                    {base.watched === false ? t("videoEditor.tools.cut.notWatchedShort") : `${read.subject}, ${read.energy}, ${read.mood}`}
                  </Typography>
                  <Tooltip title={t("videoEditor.tools.cut.notesFor")}>
                    <IconButton size="small" aria-label={t("videoEditor.tools.cut.notesFor")} aria-expanded={open?.key === clipId}
                      color={open?.key === clipId ? "primary" : "default"} onClick={() => setOpen(open?.key === clipId ? null : { key: clipId, id: clip.id })}>
                      <EditNoteIcon fontSize="inherit" />
                    </IconButton>
                  </Tooltip>
                </Box>
                {open?.key === clipId && (
                  <Box sx={{ border: 1, borderColor: "divider", borderRadius: 1, mb: 0.5 }}>
                    {base.watched === false && (
                      <Alert severity="warning" sx={{ m: 1, py: 0 }}>{t("videoEditor.tools.cut.notWatched", { why: base.problem })}</Alert>
                    )}
                    <DirectorsNotesPanel
                      clipAnalysis={read}
                      onOverride={(patch) => override(clipId, patch)}
                      onReanalyze={() => reanalyze(clip, clipId)}
                      rescanning={rescanning === clipId}
                      clipHash={hashes[clip.id] || undefined}
                      hint={t("videoEditor.tools.cut.notesHint")}
                    />
                  </Box>
                )}
              </React.Fragment>
            );
          })}
        </Box>
      )}
    </Box>
  );
};

export default CutDirector;
