// A long take: one continuous shot rendered in a single pass, with a picture
// (keyframe) pinned every few seconds. The page plans a take from a brief,
// shows its keyframes as a row that can be reordered and edited, and starts
// the two GPU stages (make keyframes, render the take). The backend keeps the
// take; every edit answers with the whole take and the page shows that.
//
// ?take=<id> opens a take.
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  Alert,
  Box,
  Button,
  Checkbox,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControl,
  InputLabel,
  LinearProgress,
  ListItemText,
  MenuItem,
  Select,
  Stack,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
} from "@mui/material";
import CloseIcon from "@mui/icons-material/Close";
import PageLayout from "../components/layout/PageLayout";
import { CardWorkspace } from "../components/board";
import EntityContextMenu from "../components/common/EntityContextMenu";
import ConfirmPopover from "../components/common/ConfirmPopover";
import MediaPickerDialog from "../components/common/MediaPickerDialog";
import LongTakeFilmstrip from "../components/longtake/LongTakeFilmstrip";
import useContextMenu from "../hooks/useContextMenu";
import {
  createLongTake,
  deleteLongTakeKeyframe,
  getLongTake,
  insertLongTakeKeyframe,
  listLongTakes,
  longTakeFileUrl,
  makeLongTakeKeyframes,
  patchLongTakePlan,
  renderLongTake,
  reorderLongTakeKeyframes,
  replanLongTake,
} from "../api/longTakeService";
import { formatUiError } from "../utils/uiError";
import { useUiTranslation } from "../i18n";

const LIGHTNING = "lightx2v-4";
const STANDARD = "standard";
const POLL_MS = 2500;
// Used until GET /long-shot answers with the backend's own limits.
const FALLBACK_LIMITS = { min_s: 4, max_s: 120, segment_s: 5 };

const apiError = (e) => formatUiError(e?.response?.data || e);

const clock = (totalSeconds) => {
  const s = Math.max(0, Math.floor(totalSeconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};

const trimSeconds = (value) => String(Math.round(Number(value) * 10) / 10);

// One multi-line text box: keyframe descriptions, motion prompts, new keyframes.
const TextDialog = ({ dialog, onClose, onSubmit }) => {
  const { t } = useUiTranslation();
  const [value, setValue] = useState("");
  useEffect(() => {
    if (dialog) setValue(dialog.value || "");
  }, [dialog]);
  const text = value.trim();
  return (
    <Dialog open={Boolean(dialog)} onClose={onClose} maxWidth="sm" fullWidth>
      <DialogTitle>{dialog?.title}</DialogTitle>
      <DialogContent>
        <TextField
          autoFocus
          fullWidth
          multiline
          minRows={3}
          maxRows={8}
          variant="filled"
          label={dialog?.label}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          sx={{ mt: 0.5 }}
        />
        {dialog?.note && (
          <Typography variant="caption" sx={{ display: "block", mt: 1, opacity: 0.7 }}>{dialog.note}</Typography>
        )}
      </DialogContent>
      <DialogActions>
        <Button color="inherit" onClick={onClose}>{t("common.cancel")}</Button>
        <Button variant="contained" disabled={!text} onClick={() => onSubmit(text)}>
          {dialog?.submitLabel}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

const LongTakePage = () => {
  const { t } = useUiTranslation();
  const [searchParams, setSearchParams] = useSearchParams();
  const takeId = searchParams.get("take") || "";

  const [takes, setTakes] = useState([]);
  const [limits, setLimits] = useState(FALLBACK_LIMITS);
  // null until the backend says whether the Lightning LoRAs are on disk.
  const [lightningInstalled, setLightningInstalled] = useState(null);
  const [take, setTake] = useState(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);

  const [brief, setBrief] = useState("");
  const [duration, setDuration] = useState("30");
  const [look, setLook] = useState("");
  const [newSpeed, setNewSpeed] = useState(LIGHTNING);
  // Image models and Cast Library members a take's keyframes can render with.
  const [keyframeModels, setKeyframeModels] = useState([]);
  const [cast, setCast] = useState([]);
  const [newModel, setNewModel] = useState("");
  const [newCast, setNewCast] = useState([]);

  const [cameraDraft, setCameraDraft] = useState("");
  const [lookDraft, setLookDraft] = useState("");
  const [now, setNow] = useState(() => Date.now());

  const [textDialog, setTextDialog] = useState(null);
  const [pickerFor, setPickerFor] = useState(null);
  const [deleteFor, setDeleteFor] = useState(null);
  const menu = useContextMenu();
  const cardEls = useRef({});

  const running = take?.status === "running";
  const plan = take?.plan || null;
  const keyframes = useMemo(() => plan?.keyframes || [], [plan]);
  const segments = plan?.segments || [];
  const segmentS = Number(take?.layout?.segment_s || limits.segment_s);
  const locked = running || saving;

  const refreshList = useCallback(async () => {
    try {
      const data = await listLongTakes();
      setTakes(data.long_shots || []);
      if (data.limits) setLimits(data.limits);
      if (typeof data.lightning_installed === "boolean") setLightningInstalled(data.lightning_installed);
      setKeyframeModels(data.keyframe_models || []);
      setCast(data.cast || []);
      if (data.default_keyframe_model) setNewModel((current) => current || data.default_keyframe_model);
    } catch (e) {
      setError(apiError(e) || t("longTake.errors.list"));
    }
  }, [t]);

  useEffect(() => {
    refreshList();
  }, [refreshList]);

  useEffect(() => {
    if (!takeId) {
      setTake(null);
      return undefined;
    }
    let alive = true;
    setLoading(true);
    getLongTake(takeId)
      .then((data) => { if (alive) setTake(data); })
      .catch((e) => {
        if (!alive) return;
        setTake(null);
        setError(apiError(e) || t("longTake.errors.load"));
      })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [takeId, t]);

  // While a stage runs the backend writes progress into the take.
  useEffect(() => {
    if (!running || !take?.id) return undefined;
    const id = take.id;
    const poll = setInterval(async () => {
      try {
        const data = await getLongTake(id);
        setTake((current) => (current?.id === id ? data : current));
        if (data.status !== "running") refreshList();
      } catch {
        // A missed poll is retried on the next tick.
      }
    }, POLL_MS);
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => {
      clearInterval(poll);
      clearInterval(tick);
    };
  }, [running, take?.id, refreshList]);

  useEffect(() => {
    setCameraDraft(plan?.camera || "");
    setLookDraft(plan?.look || "");
  }, [take?.id, plan?.camera, plan?.look]);

  const openTake = (id) => {
    setError(null);
    setSearchParams(id ? { take: id } : {}, { replace: true });
  };

  // Runs a call that answers with the take, and shows what came back.
  const apply = async (call) => {
    setSaving(true);
    setError(null);
    try {
      const data = await call();
      setTake(data);
      return data;
    } catch (e) {
      setError(apiError(e));
      return null;
    } finally {
      setSaving(false);
    }
  };

  const durationNumber = Number(duration);
  const durationValid = Number.isFinite(durationNumber) && durationNumber >= limits.min_s && durationNumber <= limits.max_s;

  const handleCreate = async () => {
    const data = await apply(() => createLongTake({
      brief: brief.trim(), durationS: durationNumber, style: look.trim(), speedProfile: newSpeed,
      keyframeModel: newModel, subjectIds: newCast,
    }));
    if (data?.id) {
      openTake(data.id);
      refreshList();
    }
  };

  const saveField = (key, draft) => {
    if (!plan || locked || draft.trim() === (plan[key] || "")) return;
    apply(() => patchLongTakePlan(take.id, { [key]: draft }));
  };

  const speed = take ? (take.settings?.speed_profile === STANDARD ? STANDARD : LIGHTNING) : newSpeed;
  const changeSpeed = (_e, value) => {
    if (!value || value === speed) return;
    if (take) apply(() => patchLongTakePlan(take.id, { settings: { speed_profile: value } }));
    else setNewSpeed(value);
  };

  const keyframeModel = take ? take.settings?.keyframe_model || "" : newModel;
  const castIds = useMemo(() => (take ? take.settings?.subject_ids || [] : newCast), [take, newCast]);
  // The models every member in `ids` has a LoRA for; null when no member is chosen.
  const sharedModels = useCallback((ids) => {
    const members = cast.filter((member) => ids.includes(member.id));
    if (!members.length) return null;
    return keyframeModels.map((m) => m.id).filter((id) => members.every((member) => member.models.includes(id)));
  }, [cast, keyframeModels]);
  const castModels = useMemo(() => sharedModels(castIds), [sharedModels, castIds]);
  const modelLabel = (id) => keyframeModels.find((m) => m.id === id)?.label || id;

  const chooseKeyframes = (model, ids) => {
    if (take) apply(() => patchLongTakePlan(take.id, { settings: { keyframe_model: model, subject_ids: ids } }));
    else {
      setNewModel(model);
      setNewCast(ids);
    }
  };
  const changeCast = (e) => {
    const ids = e.target.value;
    const shared = sharedModels(ids);
    // A member renders only on a model it has a LoRA for, so the model follows the cast.
    chooseKeyframes(shared && !shared.includes(keyframeModel) ? shared[0] : keyframeModel, ids);
  };

  const needPicture = keyframes.filter((k) => k.status !== "done" || !k.path).length;
  const havePicture = keyframes.length - needPicture;

  const regenerate = (k) =>
    apply(async () => {
      // A supplied picture is skipped by the keyframes stage until its source says to make one.
      if (k.source === "file") {
        await patchLongTakePlan(take.id, { keyframes: [{ index: k.index, source: k.can_nest ? "nest" : "render" }] });
      }
      return makeLongTakeKeyframes(take.id, [k.index]);
    });

  const maxKeyframes = Math.floor(limits.max_s / segmentS) + 1;

  const openInsert = (k, at) =>
    setTextDialog({
      kind: "insert",
      at,
      value: k.frame || "",
      title: t("longTake.dialogs.insertTitle", { seconds: trimSeconds(at * segmentS) }),
      label: t("longTake.dialogs.descriptionLabel"),
      note: t("longTake.dialogs.insertNote", { seconds: trimSeconds(keyframes.length * segmentS) }),
      submitLabel: t("longTake.dialogs.insert"),
    });

  const menuActions = (index) => {
    const k = keyframes.find((row) => row.index === index);
    if (!k) return [];
    return [
      { label: t("longTake.menu.changePicture"), disabled: locked, onClick: () => setPickerFor(k.index) },
      {
        label: t("longTake.menu.editDescription"),
        disabled: locked,
        onClick: () =>
          setTextDialog({
            kind: "frame",
            index: k.index,
            value: k.frame || "",
            title: t("longTake.dialogs.descriptionTitle", { number: k.index + 1 }),
            label: t("longTake.dialogs.descriptionLabel"),
            submitLabel: t("longTake.dialogs.save"),
          }),
      },
      {
        label: k.source === "file" ? t("longTake.menu.generate") : t("longTake.menu.regenerate"),
        disabled: locked || !(k.frame || "").trim(),
        onClick: () => regenerate(k),
      },
      {
        label: t("longTake.menu.insertBefore"),
        dividerBefore: true,
        disabled: locked || keyframes.length >= maxKeyframes,
        onClick: () => openInsert(k, k.index),
      },
      {
        label: t("longTake.menu.insertAfter"),
        disabled: locked || keyframes.length >= maxKeyframes,
        onClick: () => openInsert(k, k.index + 1),
      },
      {
        label: t("longTake.menu.delete"),
        icon: <CloseIcon fontSize="small" />,
        dividerBefore: true,
        disabled: locked || keyframes.length <= 2,
        color: "error.main",
        onClick: () => setDeleteFor({ index: k.index, hasFile: Boolean(k.path), anchorEl: cardEls.current[k.index] || null }),
      },
    ];
  };

  const submitText = async (text) => {
    const d = textDialog;
    setTextDialog(null);
    if (d.kind === "frame") await apply(() => patchLongTakePlan(take.id, { keyframes: [{ index: d.index, frame: text }] }));
    else if (d.kind === "motion") await apply(() => patchLongTakePlan(take.id, { segments: [{ index: d.index, motion: text }] }));
    else await apply(() => insertLongTakeKeyframe(take.id, { at: d.at, frame: text }));
  };

  const editMotion = (index) => {
    const seg = segments.find((row) => row.index === index);
    if (!seg) return;
    setTextDialog({
      kind: "motion",
      index,
      value: seg.motion || "",
      title: t("longTake.dialogs.motionTitle", { from: trimSeconds(index * segmentS), to: trimSeconds((index + 1) * segmentS) }),
      label: t("longTake.dialogs.motionLabel"),
      submitLabel: t("longTake.dialogs.save"),
    });
  };

  const elapsed = running && take.stage_started_at ? clock(now / 1000 - Number(take.stage_started_at)) : "0:00";
  const progressText = running
    ? t(`longTake.progress.${take.stage}`, { elapsed, done: havePicture, total: keyframes.length, defaultValue: t("longTake.status.running") })
    : null;

  const finalUrl = longTakeFileUrl(take?.final_url);
  // The list holds the newest takes; one opened by link may be older.
  const pickerRows = take && !takes.some((row) => row.id === take.id) ? [take, ...takes] : takes;

  const speedSwitch = (
    <Box>
      <Box sx={{ display: "flex", alignItems: "center", gap: 1 }}>
        <Typography variant="caption" sx={{ fontWeight: "bold" }}>{t("longTake.speed.label")}</Typography>
        <ToggleButtonGroup size="small" exclusive value={speed} onChange={changeSpeed} disabled={locked}>
          <ToggleButton value={LIGHTNING} sx={{ py: 0.25, textTransform: "none" }}>{t("longTake.speed.lightning")}</ToggleButton>
          <ToggleButton value={STANDARD} sx={{ py: 0.25, textTransform: "none" }}>{t("longTake.speed.standard")}</ToggleButton>
        </ToggleButtonGroup>
      </Box>
      {speed === LIGHTNING && (take ? take.lightning_installed : lightningInstalled) === false && (
        <Typography variant="caption" color="warning.main" sx={{ display: "block", mt: 0.5 }}>
          {t("longTake.speed.lightningMissing")}
        </Typography>
      )}
    </Box>
  );

  // A take keeps its model even when that model is no longer installed.
  const modelRows = keyframeModel && !keyframeModels.some((m) => m.id === keyframeModel)
    ? [{ id: keyframeModel, label: keyframeModel }, ...keyframeModels]
    : keyframeModels;
  const keyframeChoice = (
    <Box>
      <Box sx={{ display: "flex", gap: 1.25 }}>
        <FormControl variant="filled" size="small" disabled={locked} sx={{ flex: 1, minWidth: 0 }}>
          <InputLabel>{t("longTake.keyframeModel.label")}</InputLabel>
          <Select value={keyframeModel} onChange={(e) => chooseKeyframes(e.target.value, castIds)}>
            {modelRows.map((m) => {
              const noLora = Boolean(castModels) && !castModels.includes(m.id);
              return (
                <MenuItem key={m.id} value={m.id} disabled={noLora}>
                  <ListItemText primary={m.label} secondary={noLora ? t("longTake.keyframeModel.noLora") : null} />
                </MenuItem>
              );
            })}
          </Select>
        </FormControl>
        <FormControl variant="filled" size="small" disabled={locked || !cast.length} sx={{ flex: 1, minWidth: 0 }}>
          <InputLabel shrink>{t("longTake.cast.label")}</InputLabel>
          <Select
            multiple
            displayEmpty
            value={castIds}
            onChange={changeCast}
            renderValue={(ids) =>
              ids.length
                ? ids.map((id) => cast.find((member) => member.id === id)?.name || `#${id}`).join(", ")
                : t(cast.length ? "longTake.cast.none" : "longTake.cast.empty")
            }
          >
            {cast.map((member) => {
              const chosen = castIds.includes(member.id);
              // Refused when no installed model has a LoRA from every chosen member and this one.
              const fits = chosen || (sharedModels([...castIds, member.id]) || []).length > 0;
              return (
                <MenuItem key={member.id} value={member.id} disabled={!fits}>
                  <Checkbox size="small" checked={chosen} sx={{ py: 0 }} />
                  <ListItemText
                    primary={member.name}
                    secondary={fits ? member.models.map(modelLabel).join(", ") : t("longTake.cast.noSharedModel")}
                  />
                </MenuItem>
              );
            })}
          </Select>
        </FormControl>
      </Box>
      {take?.nest_model && (
        <Typography variant="caption" sx={{ display: "block", mt: 0.5, opacity: 0.7 }}>
          {t("longTake.keyframeModel.nestNote", { model: modelLabel(keyframeModel), painter: modelLabel(take.nest_model) })}
        </Typography>
      )}
    </Box>
  );

  const takeCard = (
    <Box sx={{ p: 1.5 }}>
      <Stack spacing={1.25}>
        <FormControl variant="filled" size="small" fullWidth>
          <InputLabel>{t("longTake.picker.label")}</InputLabel>
          <Select value={takeId && !pickerRows.some((row) => row.id === takeId) ? "" : takeId} displayEmpty onChange={(e) => openTake(e.target.value)}>
            <MenuItem value="">{t("longTake.picker.new")}</MenuItem>
            {pickerRows.map((row) => (
              <MenuItem key={row.id} value={row.id}>
                {(row.title || row.brief || t("longTake.picker.untitled")).slice(0, 80)}
                {" · "}
                {t("longTake.picker.seconds", { seconds: trimSeconds(row.duration_s) })}
              </MenuItem>
            ))}
          </Select>
        </FormControl>

        {error && <Alert severity="error" onClose={() => setError(null)}>{error}</Alert>}

        {!takeId && (
          <>
            <TextField
              variant="filled"
              size="small"
              fullWidth
              multiline
              minRows={2}
              maxRows={4}
              label={t("longTake.form.brief")}
              helperText={t("longTake.form.briefHelp")}
              value={brief}
              onChange={(e) => setBrief(e.target.value)}
            />
            <Box sx={{ display: "flex", gap: 1.25, alignItems: "flex-start" }}>
              <TextField
                variant="filled"
                size="small"
                type="number"
                label={t("longTake.form.duration")}
                helperText={t("longTake.form.durationHelp", { min: limits.min_s, max: limits.max_s, step: limits.segment_s })}
                error={!durationValid}
                value={duration}
                onChange={(e) => setDuration(e.target.value)}
                slotProps={{ htmlInput: { min: limits.min_s, max: limits.max_s, step: limits.segment_s } }}
                sx={{ width: 220 }}
              />
              <TextField
                variant="filled"
                size="small"
                label={t("longTake.form.look")}
                helperText={t("longTake.form.lookHelp")}
                value={look}
                onChange={(e) => setLook(e.target.value)}
                sx={{ flex: 1 }}
              />
            </Box>
            {keyframeChoice}
            <Box sx={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 1.5, flexWrap: "wrap" }}>
              {speedSwitch}
              <Button
                variant="contained"
                disabled={saving || !brief.trim() || !durationValid}
                startIcon={saving ? <CircularProgress size={16} color="inherit" /> : null}
                onClick={handleCreate}
              >
                {saving ? t("longTake.form.planning") : t("longTake.form.plan")}
              </Button>
            </Box>
          </>
        )}

        {takeId && loading && !take && <CircularProgress size={22} />}

        {take && (
          <>
            <Box>
              <Typography variant="caption" sx={{ fontWeight: "bold", display: "block" }}>{t("longTake.form.brief")}</Typography>
              <Typography variant="body2" title={take.brief} sx={{ display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical", overflow: "hidden" }}>
                {take.brief}
              </Typography>
              <Box sx={{ display: "flex", alignItems: "center", gap: 1, mt: 0.5 }}>
                <Chip
                  size="small"
                  color={take.status === "failed" ? "error" : take.status === "done" ? "success" : "default"}
                  label={t(`longTake.status.${take.status}`, { defaultValue: take.status })}
                />
                <Typography variant="caption" sx={{ opacity: 0.7 }}>
                  {t("longTake.facts", {
                    seconds: trimSeconds(take.layout?.total_s ?? take.duration_s),
                    keyframes: take.layout?.keyframes ?? keyframes.length,
                    width: take.settings?.width,
                    height: take.settings?.height,
                  })}
                </Typography>
              </Box>
            </Box>

            {take.status === "failed" && take.error && <Alert severity="error">{take.error}</Alert>}

            {plan && (
              <Box sx={{ display: "flex", gap: 1.25 }}>
                <TextField
                  variant="filled"
                  size="small"
                  multiline
                  maxRows={2}
                  label={t("longTake.form.camera")}
                  value={cameraDraft}
                  disabled={locked}
                  onChange={(e) => setCameraDraft(e.target.value)}
                  onBlur={() => saveField("camera", cameraDraft)}
                  sx={{ flex: 1 }}
                />
                <TextField
                  variant="filled"
                  size="small"
                  multiline
                  maxRows={2}
                  label={t("longTake.form.look")}
                  value={lookDraft}
                  disabled={locked}
                  onChange={(e) => setLookDraft(e.target.value)}
                  onBlur={() => saveField("look", lookDraft)}
                  sx={{ flex: 1 }}
                />
              </Box>
            )}

            {plan && keyframeChoice}

            {running && (
              <Box>
                <Typography variant="caption">{progressText}</Typography>
                <LinearProgress
                  variant={take.stage === "keyframes" && keyframes.length ? "determinate" : "indeterminate"}
                  value={keyframes.length ? (havePicture / keyframes.length) * 100 : 0}
                  sx={{ mt: 0.5, borderRadius: 1 }}
                />
              </Box>
            )}

            {plan ? (
              <Box sx={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 1.5, flexWrap: "wrap" }}>
                {speedSwitch}
                <Box sx={{ display: "flex", gap: 1 }}>
                  <Button variant="outlined" disabled={locked || needPicture === 0} onClick={() => apply(() => makeLongTakeKeyframes(take.id))}>
                    {t("longTake.actions.makeKeyframes")}
                  </Button>
                  <Button variant="contained" disabled={locked || needPicture > 0} onClick={() => apply(() => renderLongTake(take.id))}>
                    {t("longTake.actions.renderTake")}
                  </Button>
                </Box>
              </Box>
            ) : (
              !running && (
                <Box>
                  <Button variant="contained" disabled={saving} onClick={() => apply(() => replanLongTake(take.id))}>
                    {t("longTake.form.replan")}
                  </Button>
                </Box>
              )
            )}
            {plan && !running && (
              <Typography variant="caption" sx={{ opacity: 0.7, mt: -0.5 }}>
                {needPicture > 0 ? t("longTake.actions.keyframesNeeded", { count: needPicture }) : t("longTake.actions.keyframesReady")}
              </Typography>
            )}
          </>
        )}
      </Stack>
    </Box>
  );

  const playerCard = (
    <Box sx={{ p: 1.5, height: "100%", display: "flex", flexDirection: "column", gap: 1, boxSizing: "border-box" }}>
      {finalUrl ? (
        <>
          <Box sx={{ flex: 1, minHeight: 0, borderRadius: 2, overflow: "hidden", bgcolor: "#000" }}>
            <video key={finalUrl} src={finalUrl} controls loop muted style={{ width: "100%", height: "100%", objectFit: "contain", display: "block" }} />
          </Box>
          <Box>
            <Button variant="outlined" size="small" component="a" href={finalUrl} download>
              {t("longTake.actions.download")}
            </Button>
          </Box>
        </>
      ) : (
        <Typography variant="body2" sx={{ opacity: 0.6 }}>
          {take?.render ? t("longTake.player.cleared") : t("longTake.player.empty")}
        </Typography>
      )}
    </Box>
  );

  const stripCard = keyframes.length ? (
    <Box sx={{ height: "100%", display: "flex", flexDirection: "column" }}>
      <Typography variant="caption" sx={{ px: 1.5, pt: 1, opacity: 0.6 }}>{t("longTake.strip.hint")}</Typography>
      <Box sx={{ flex: 1, minHeight: 0 }}>
        <LongTakeFilmstrip
          keyframes={keyframes}
          segments={segments}
          segmentSeconds={segmentS}
          disabled={locked}
          onReorder={(order) => apply(() => reorderLongTakeKeyframes(take.id, order))}
          onMenu={(e, index) => menu.open(e, index)}
          onEditMotion={editMotion}
          cardRef={(index, el) => { cardEls.current[index] = el; }}
        />
      </Box>
    </Box>
  ) : (
    <Typography variant="body2" sx={{ p: 1.5, opacity: 0.6 }}>
      {take ? t("longTake.strip.noPlan") : t("longTake.strip.empty")}
    </Typography>
  );

  return (
    <PageLayout title={t("longTake.title")} subtitle={t("longTake.subtitle")}>
      <CardWorkspace
        boardKey="long-take"
        cards={[
          { id: "take", title: t("longTake.cards.take"), layout: { x: 0, y: 0, w: 95, h: 46 }, body: takeCard },
          { id: "player", title: t("longTake.cards.player"), layout: { x: 95, y: 0, w: 80, h: 46 }, body: playerCard },
          { id: "filmstrip", title: t("longTake.cards.filmstrip"), layout: { x: 0, y: 46, w: 175, h: 40 }, body: stripCard },
        ]}
      />

      <EntityContextMenu
        anchorPosition={menu.anchorPosition}
        onClose={menu.close}
        actions={menu.payload != null ? menuActions(menu.payload) : []}
      />
      <TextDialog dialog={textDialog} onClose={() => setTextDialog(null)} onSubmit={submitText} />
      <MediaPickerDialog
        open={pickerFor != null}
        kind="image"
        title={pickerFor != null ? t("longTake.dialogs.pickPicture", { number: pickerFor + 1 }) : undefined}
        onPick={(docs) => {
          const doc = docs?.[0];
          const index = pickerFor;
          if (doc && index != null) apply(() => patchLongTakePlan(take.id, { keyframes: [{ index, image: String(doc.id) }] }));
        }}
        onClose={() => setPickerFor(null)}
      />
      <ConfirmPopover
        anchorEl={deleteFor?.anchorEl || null}
        message={
          deleteFor
            ? t(deleteFor.hasFile ? "longTake.dialogs.deleteWithFile" : "longTake.dialogs.deleteNoFile", {
              number: deleteFor.index + 1,
              seconds: trimSeconds((keyframes.length - 2) * segmentS),
            })
            : ""
        }
        confirmLabel={t("longTake.dialogs.deleteConfirm")}
        onConfirm={async () => {
          try {
            setTake(await deleteLongTakeKeyframe(take.id, deleteFor.index));
          } catch (e) {
            throw new Error(apiError(e));
          }
        }}
        onClose={() => setDeleteFor(null)}
      />
    </PageLayout>
  );
};

export default LongTakePage;
