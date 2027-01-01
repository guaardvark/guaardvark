// The Video Gen Settings card: how to make it. GPU mode and pipeline, the
// model and the clip's shape, the finish, and under More options what is set
// once and left alone. Sections are plain headings, not panels in the card.

import React, { memo, useState } from "react";
import {
  Box,
  Button,
  Collapse,
  FormControl,
  IconButton,
  InputLabel,
  MenuItem,
  Select,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import {
  ExpandLess,
  ExpandMore,
  InfoOutlined,
  OpenInNew as OpenInNewIcon,
  Tune as ManageModelsIcon,
} from "@mui/icons-material";
import useNoGpu from "../../../hooks/useNoGpu";
import GpuGateBanner from "../../common/GpuGateBanner";
import { SettingChip, ChoiceChips, ActionButton, Line, Sep, Hint } from "../../settings/ui";
import ChangedDot from "../../settings/ui/ChangedDot";
import {
  WAN5B_SAMPLER_PROFILES,
  MOTION_PRESETS,
  OUTPUT_QUALITY_TIERS,
  DEFAULT_KEYFRAME_MODEL,
  PROMPT_STYLES,
  VIDEO_SIZE_PRESETS,
  MODEL_OPTIONS,
  MODEL_DEFAULT_GUIDANCE,
  familyType,
  isCogVideoXModel,
  MAX_SEED,
  isLtxModel,
  isMinimaxModel,
} from "../../../constants/videoGeneratorPresets";
import { comfyUiLink } from "../../../utils/comfyUiLink";
import VideoGenEffectiveSettings from "../VideoGenEffectiveSettings";
import SpeakLineDialog from "../SpeakLineDialog";
import LipSyncSwitch from "../../filmcrew/LipSyncSwitch";
import { LIP_SYNC_CINEMA_SIZE } from "../../../utils/videoSteps";
import { VideoAdapterChips, VideoTextEncoderSelect } from "../VideoLoraPanel";
import { Trans } from "../../../i18n";
import { stripGlyph, composeCardSx } from "../videoGenPage";
import { useUiTranslation } from "../../../i18n";
import { CommercialBlockChip, CommercialBlockNote } from "../../models/CommercialBlock";

// Low VRAM is kept per browser; where storage refuses the write it still
// holds for this visit, and the rest of the toggle goes ahead.
const rememberLowVram = (on) => {
  try {
    localStorage.setItem("lowVramMode", on ? "true" : "false");
  } catch {
    // The page state already changed.
  }
};

// More options open or closed, kept per browser.
const MORE_KEY = "videoGenMoreOptions";
const readMoreOpen = () => {
  try {
    return localStorage.getItem(MORE_KEY) === "open";
  } catch {
    return false;
  }
};

const infoSx = { fontSize: 15, color: "text.secondary", verticalAlign: "middle", ml: 0.5 };

/** A section heading inside the card; `help` goes on an info mark. */
const Section = ({ title, help, children }) => (
  <Box sx={{ display: "flex", flexDirection: "column", gap: 1 }}>
    <Typography variant="overline" sx={{ color: "text.secondary", lineHeight: 1.6, mb: -0.5 }}>
      {title}
      {help && (
        <Tooltip title={help} arrow>
          <InfoOutlined sx={infoSx} />
        </Tooltip>
      )}
    </Typography>
    {children}
  </Box>
);

/**
 * One choice on one line: its label, then its chips. A note that explains why
 * the chips are off (`noteInline`) stays in view after them; any other note is
 * on hover over the label, so a narrow card keeps one line per choice.
 */
const ChipRow = ({ label, note, noteInline = false, children }) => (
  <Box sx={{ display: "flex", alignItems: "center", flexWrap: "wrap", columnGap: 1, rowGap: 0.5, minWidth: 0 }}>
    <Tooltip title={note && !noteInline ? note : ""} arrow placement="top-start">
      <Typography
        component="span"
        sx={{
          width: 64,
          flexShrink: 0,
          fontSize: "0.66rem",
          letterSpacing: 1,
          textTransform: "uppercase",
          color: "text.secondary",
          ...(note && !noteInline && { textDecoration: "underline dotted", textUnderlineOffset: 3, cursor: "help" }),
        }}
      >
        {label}
      </Typography>
    </Tooltip>
    {children}
    {note && noteInline && (
      <Typography component="span" variant="caption" sx={{ color: "text.secondary", opacity: 0.75 }}>
        {note}
      </Typography>
    )}
  </Box>
);

function VideoSettingsCard({
  advancedParams,
  allowedAspectRatios,
  anyModelReady,
  applicableAdapters,
  applicableEncoders,
  keyframeImageLoras,
  aspectRatio,
  audioGuide,
  availableModels,
  blockDetail,
  blockReason,
  canQueue,
  castError,
  castIdentityLocked,
  castSubjects,
  cinematicKeyframe,
  comfyUiUrl,
  computedParams,
  controlsDisabled,
  directorGuidance,
  durationPreset,
  durationPresets,
  faceRestoreAvailable,
  faceRestoreModelReady,
  faceRestoreNodeAvailable,
  fetaEnabled,
  fetaWeight,
  gpuBusy,
  handleAudioGuideUpload,
  handleGenerate,
  highConsistencyMode,
  inputMode,
  isGenerating,
  isUploadingAudioGuide,
  keyframeModel,
  keyframeModelOptions,
  // The keyframe models as installed on this machine ({ id, installed }), or null while unknown.
  keyframeRows,
  // The name of the model being installed for the keyframe still, or null.
  keyframeInstalling,
  lipSync,
  lipSyncActive,
  lipSyncCheck,
  lipSyncRun,
  lipSyncSteps,
  lowVramClampApplies,
  lowVramMode,
  model,
  modelCaps,
  modelMeta,
  modelRows,
  motionPreset,
  offeredStyles,
  onModelsChanged,
  postUpscale,
  profileSteps,
  promptControls,
  promptStyle,
  qualityChipOptions,
  qualityPreset,
  qualityTier,
  selectedSubjectIds,
  setAdvancedParams,
  setAspectRatio,
  setAudioGuide,
  setCastReload,
  setCinematicKeyframe,
  setDirectorGuidance,
  setDurationPreset,
  setFetaEnabled,
  setFetaWeight,
  setHighConsistencyMode,
  setHighlightModelId,
  setKeyframeModel,
  setLipSync,
  setLipSyncCheck,
  setLipSyncProfile,
  setLipSyncSteps,
  setLowVramMode,
  setModel,
  setMotionPreset,
  setPostUpscale,
  toggleFaceRestore,
  faceRestoreInstalling,
  faceRestoreSizeMb,
  upscalerReady,
  upscalerInstalling,
  upscalerSizeMb,
  setPromptStyle,
  setQualityPreset,
  setQualityTier,
  setSelectedSubjectIds,
  setStoryboardMode,
  setStoryboardShots,
  setVideoModelsModalOpen,
  setVideoSize,
  showStart,
  speedChoice,
  storyboardMode,
  storyboardShots,
  videoSize,
  voiceClips,
}) {
  const noGpu = useNoGpu();
  const { t } = useUiTranslation();
  const shownKeyframeModel = keyframeModel === "from-lora" ? DEFAULT_KEYFRAME_MODEL : keyframeModel;
  const keyframeMissing = (id) => keyframeRows?.find((row) => row.id === id)?.installed === false;
  const [moreOpen, setMoreOpen] = useState(readMoreOpen);
  const [speakLineOpen, setSpeakLineOpen] = useState(false);
  const toggleMore = () => {
    const next = !moreOpen;
    setMoreOpen(next);
    try {
      localStorage.setItem(MORE_KEY, next ? "open" : "closed");
    } catch {
      // Still opens for this visit.
    }
  };

  // Opens Manage Video Models at the first LoRA the speed profile lacks.
  const installSpeed = (option) => {
    setHighlightModelId(option.missing[0].id);
    setVideoModelsModalOpen(true);
  };

  const pickSpeed = (key) => {
    const picked = speedChoice.options.find((o) => o.key === key);
    setAdvancedParams({ ...advancedParams, speed_profile: key });
    if (picked && !picked.installed) installSpeed(picked);
  };

  const meta = modelMeta[model];
  const isCog = isCogVideoXModel(model, meta);
  const noCfg = modelCaps?.cfg === false || isMinimaxModel(model, meta);
  // Something under More options differs from what a fresh page sends for this
  // model. Prompt style is left out: its default follows the model's own list.
  const defaultGuidance = MODEL_OPTIONS[model]?.defaultGuidance ?? MODEL_DEFAULT_GUIDANCE[familyType(model, meta)];
  const moreChanged =
    (!noCfg && defaultGuidance != null && Number(advancedParams.guidance_scale) !== defaultGuidance) ||
    Number(advancedParams.frames_per_batch) !== 1 ||
    (!!MODEL_OPTIONS[model]?.samplerProfiles && advancedParams.wan_sampler_profile !== "official") ||
    (modelCaps?.style_embeddings?.length > 0 && !!advancedParams.style_embedding) ||
    applicableEncoders.some((e) => e.id === advancedParams.text_encoder);
  const fetaOn = fetaEnabled || qualityTier === "cinema" || highConsistencyMode;
  const comfyUrl = comfyUiLink(window.location.hostname, comfyUiUrl);
  const license = meta?.license?.name
    ? `${meta.license.attribution} · ${meta.license.name}. ${meta.license.note}`
    : "";
  const chipOptions = (entries, glyph = true) =>
    entries.map(([key, preset]) => ({
      value: key,
      label: glyph ? stripGlyph(preset.label) : preset.label,
      tooltip: preset.description,
    }));

  // The voice a clip performs: an audio-in model's guide, or the voice of a lip-sync clip.
  const audioPicker = (
    <Box sx={{ display: "flex", alignItems: "center", gap: 0.75 }}>
      <FormControl size="small" fullWidth>
        <InputLabel>{t("videoGenerator.finish.audioToPerform")}</InputLabel>
        <Select
          value={audioGuide?.path || ""}
          onChange={(e) => {
            if (audioGuide?.spoken && e.target.value === audioGuide.path) return;
            const clip = voiceClips.find((c) => c.path === e.target.value);
            setAudioGuide(clip ? { path: clip.path, name: clip.filename } : null);
          }}
          label={t("videoGenerator.finish.audioToPerform")}
        >
          <MenuItem value="">{t("videoGenerator.common.none")}</MenuItem>
          {voiceClips.map((c) => (
            <MenuItem key={c.id || c.path} value={c.path}>{c.filename}</MenuItem>
          ))}
          {audioGuide?.spoken && (
            <MenuItem value={audioGuide.path}>{audioGuide.name}</MenuItem>
          )}
        </Select>
      </FormControl>
      <ActionButton tooltip={t("videoGenerator.speakLine.openTooltip")} onClick={() => setSpeakLineOpen(true)}>
        {t("videoGenerator.speakLine.open")}
      </ActionButton>
      <ActionButton component="label" loading={isUploadingAudioGuide}>
        {t("videoGenerator.finish.upload")}
        <input
          type="file"
          accept="audio/*"
          hidden
          onChange={(e) => {
            handleAudioGuideUpload(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
      </ActionButton>
      <SpeakLineDialog
        open={speakLineOpen}
        onClose={() => setSpeakLineOpen(false)}
        clipSeconds={!lipSyncActive && computedParams?.duration_frames && computedParams?.fps
          ? computedParams.duration_frames / computedParams.fps : null}
        guide={audioGuide}
        onSpoken={setAudioGuide}
      />
    </Box>
  );

  return (
    <Box sx={{ ...composeCardSx(controlsDisabled), gap: 2, p: 1.5 }}>
      {/* GPU mode, and the pipeline that writes shots and keeps identity. */}
      <Section title={t("videoGenerator.pipeline.title")} help={inputMode !== "references" ? t("videoGenerator.pipeline.description") : undefined}>
        <Line>
          <SettingChip
            label={t("videoGenerator.mode.lowVram")}
            on={lowVramMode}
            note={lowVramMode ? (lowVramClampApplies ? t("videoGenerator.mode.nextJob") : t("videoGenerator.mode.notForModel")) : undefined}
            tooltip={lowVramClampApplies || !lowVramMode
              ? t("videoGenerator.mode.lowVramTooltip")
              : t("videoGenerator.mode.lowVramOtherModel")}
            onToggle={(next) => {
              setLowVramMode(next);
              rememberLowVram(next);
              if (next && highConsistencyMode) setHighConsistencyMode(false);
            }}
          />
          <SettingChip
            label={t("videoGenerator.mode.highConsistency")}
            on={highConsistencyMode}
            tooltip={t("videoGenerator.mode.highConsistencyTooltip")}
            onToggle={(next) => {
              setHighConsistencyMode(next);
              if (next && lowVramMode) {
                setLowVramMode(false);
                rememberLowVram(false);
              }
            }}
          />
          {inputMode !== "references" && (
            <>
              <Sep />
              <SettingChip
                label={t("videoGenerator.pipeline.keyframe")}
                on={cinematicKeyframe || selectedSubjectIds.length > 0}
                disabled={selectedSubjectIds.length > 0}
                tooltip={
                  selectedSubjectIds.length > 0
                    ? t("videoGenerator.pipeline.keyframeCast")
                    : t("videoGenerator.pipeline.keyframeTooltip")
                }
                onToggle={setCinematicKeyframe}
              />
              <SettingChip
                label={t("videoGenerator.pipeline.storyboard")}
                on={storyboardMode}
                tooltip={t("videoGenerator.pipeline.storyboardTooltip")}
                onToggle={setStoryboardMode}
              />
              {storyboardMode && (
                <TextField
                  type="number"
                  label={t("videoGenerator.pipeline.shots")}
                  value={storyboardShots}
                  onChange={(e) => setStoryboardShots(Math.max(1, Math.min(50, parseInt(e.target.value, 10) || 1)))}
                  size="small"
                  sx={{ width: 80 }}
                  slotProps={{ htmlInput: { min: 1, max: 50 } }}
                />
              )}
            </>
          )}
        </Line>
        {inputMode === "image" && (
          <>
            <LipSyncSwitch
              on={lipSync}
              onChange={setLipSync}
              rows={modelRows}
              onInstalled={onModelsChanged}
              hintKey="videoGenerator.lipSync.pageHint"
            />
            {lipSyncActive && (
              <>
                {audioPicker}
                <Line>
                  <SettingChip
                    label={t("videoGenerator.lipSync.check")}
                    on={lipSyncCheck}
                    tooltip={t("videoGenerator.lipSync.checkHint")}
                    onToggle={setLipSyncCheck}
                  />
                </Line>
                <Line>
                  <FormControl size="small" className="grow">
                    <InputLabel>{t("videoGenerator.lipSync.quality")}</InputLabel>
                    <Select
                      value={lipSyncRun.speed}
                      onChange={(e) => setLipSyncProfile(e.target.value)}
                      label={t("videoGenerator.lipSync.quality")}
                    >
                      {lipSyncRun.options.map((o) => (
                        <MenuItem key={o.key} value={o.key} disabled={!o.installed}>
                          {o.installed ? o.label : `${o.label} · ${t("videoGenerator.tiles.notInstalled")}`}
                        </MenuItem>
                      ))}
                    </Select>
                  </FormControl>
                  {["full", "cinema"].includes(lipSyncRun.quality) && (
                    <TextField
                      size="small"
                      label={t("videoGenerator.clip.steps")}
                      placeholder={String(lipSyncRun.steps ?? "")}
                      value={lipSyncSteps}
                      slotProps={{ htmlInput: { inputMode: "numeric" }, inputLabel: { shrink: true } }}
                      onChange={(e) => setLipSyncSteps(e.target.value.replace(/\D/g, "").slice(0, 2))}
                      sx={{ width: 90 }}
                    />
                  )}
                </Line>
                {lipSyncRun.quality === "quick" && <Hint>{t("videoGenerator.lipSync.quickHint")}</Hint>}
                {lipSyncRun.quality === "full" && <Hint>{t("videoGenerator.lipSync.fullQualityHint", { steps: lipSyncRun.steps })}</Hint>}
                {lipSyncRun.quality === "cinema" && (
                  <Hint>{t("videoGenerator.lipSync.cinemaHint", { size: LIP_SYNC_CINEMA_SIZE })}</Hint>
                )}
              </>
            )}
          </>
        )}
        {inputMode !== "references" && (
          <>
            {storyboardMode && (
              <TextField
                value={directorGuidance}
                onChange={(e) => setDirectorGuidance(e.target.value)}
                placeholder={t("videoGenerator.pipeline.guidancePlaceholder")}
                size="small"
                fullWidth
              />
            )}
            <Collapse in={cinematicKeyframe || selectedSubjectIds.length > 0} unmountOnExit>
              {castIdentityLocked ? (
                <Hint>{t("videoGenerator.pipeline.keyframeFromCast")}</Hint>
              ) : (
                <>
                  <FormControl size="small" fullWidth>
                    <InputLabel>{t("videoGenerator.pipeline.keyframeModel")}</InputLabel>
                    <Select
                      value={shownKeyframeModel}
                      onChange={(e) => setKeyframeModel(e.target.value)}
                      label={t("videoGenerator.pipeline.keyframeModel")}
                    >
                      {keyframeModelOptions.map(([key, cfg]) => (
                        <MenuItem key={key} value={key}>
                          {keyframeMissing(key)
                            ? t("videoGenerator.pipeline.keyframeNotInstalled", { name: cfg.label })
                            : cfg.label}
                        </MenuItem>
                      ))}
                    </Select>
                  </FormControl>
                  {keyframeInstalling && (
                    <Hint>{t("videoGenerator.pipeline.keyframeInstalling", { name: keyframeInstalling })}</Hint>
                  )}
                  {!keyframeInstalling && keyframeMissing(shownKeyframeModel) && (
                    <Hint>
                      {t("videoGenerator.pipeline.keyframeInstallsOnGenerate", {
                        name: keyframeModelOptions.find(([key]) => key === shownKeyframeModel)?.[1]?.label || shownKeyframeModel,
                      })}
                    </Hint>
                  )}
                </>
              )}
              {keyframeImageLoras && <Box sx={{ mt: 1 }}>{keyframeImageLoras}</Box>}
            </Collapse>
            {/* Cast: only when a character is trained; its help on the label. */}
            {castSubjects.length > 0 && (
              <Box sx={{ display: "flex", alignItems: "center", gap: 0.5 }}>
                <FormControl size="small" fullWidth>
                  <InputLabel>{t("videoGenerator.pipeline.cast")}</InputLabel>
                  <Select
                    multiple
                    value={selectedSubjectIds}
                    onChange={(e) => {
                      const v = e.target.value;
                      setSelectedSubjectIds(typeof v === "string" ? v.split(",").map(Number) : v);
                    }}
                    label={t("videoGenerator.pipeline.cast")}
                    renderValue={(sel) =>
                      castSubjects.filter((s) => sel.includes(s.id)).map((s) => s.name).join(", ") || t("videoGenerator.common.none")
                    }
                  >
                    {castSubjects.map((s) => (
                      <MenuItem key={s.id} value={s.id}>
                        {s.name}{s.trigger_word ? ` (${s.trigger_word})` : ""}
                      </MenuItem>
                    ))}
                  </Select>
                </FormControl>
                <Tooltip title={t("videoGenerator.pipeline.castHelp")} arrow>
                  <InfoOutlined fontSize="small" sx={{ color: "text.secondary", flexShrink: 0 }} />
                </Tooltip>
              </Box>
            )}
            {castError && (
              <Hint sx={{ color: "error.main" }}>
                <Trans
                  i18nKey="videoGenerator.pipeline.castLoadFailed"
                  values={{ reason: castError }}
                  components={{
                    retry: (
                      <Box
                        component="button"
                        type="button"
                        onClick={() => setCastReload((n) => n + 1)}
                        sx={{ background: "none", border: 0, p: 0, color: "inherit", textDecoration: "underline", cursor: "pointer", font: "inherit" }}
                      />
                    ),
                  }}
                />
              </Hint>
            )}
          </>
        )}
      </Section>

      <Section title={t("videoGenerator.clip.title")}>
        <Box sx={{ display: "flex", alignItems: "center", gap: 0.5 }}>
          <FormControl size="small" fullWidth>
            <InputLabel>{t("videoGenerator.clip.model")}</InputLabel>
            <Select value={model} onChange={(e) => setModel(e.target.value)} label={t("videoGenerator.clip.model")}>
              {availableModels.map(([key, opt]) => (
                <MenuItem key={key} value={key} disabled={Boolean(opt.blocked)}>
                  {opt.blocked ? `${opt.label} (${t("models.shared.notCommercial")})` : opt.label}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
          <Tooltip title={t("videoGenerator.clip.manageModels")} arrow>
            <IconButton size="small" onClick={() => setVideoModelsModalOpen(true)} aria-label={t("videoGenerator.clip.manageModels")}>
              <ManageModelsIcon fontSize="small" />
            </IconButton>
          </Tooltip>
          <Tooltip title={`ComfyUI: ${t("videoGenerator.clip.comfyTooltip", { url: comfyUrl })}`} arrow>
            <IconButton size="small" onClick={() => window.open(comfyUrl, "_blank", "noopener")} aria-label="ComfyUI">
              <OpenInNewIcon fontSize="small" />
            </IconButton>
          </Tooltip>
        </Box>
        {license && (
          <Typography variant="caption" noWrap title={license} sx={{ color: "text.secondary", mt: -0.5 }}>
            {license}
          </Typography>
        )}
        <CommercialBlockNote row={meta} sx={{ mt: -0.5 }} />
        <CommercialBlockChip row={meta} sx={{ alignSelf: "flex-start" }} />
        {/* Said beside the model, where the offer to install one is. */}
        {noGpu && <GpuGateBanner needsGpu="video" />}
        {!noGpu && anyModelReady === false && <Hint sx={{ color: "warning.main" }}>{t("videoGenerator.clip.noModel")}</Hint>}
        <VideoAdapterChips
          adapters={applicableAdapters}
          selected={advancedParams.adapters || []}
          onToggle={(id, on) => {
            setAdvancedParams((prev) => {
              const cur = prev.adapters || [];
              if (on) return cur.includes(id) ? prev : { ...prev, adapters: [...cur, id] };
              return { ...prev, adapters: cur.filter((x) => x !== id) };
            });
          }}
          strengths={advancedParams.adapter_strengths}
          onStrength={(id, strength) => {
            setAdvancedParams((prev) => {
              const next = { ...(prev.adapter_strengths || {}) };
              if (strength == null) delete next[id];
              else next[id] = strength;
              return { ...prev, adapter_strengths: next };
            });
          }}
        />
        {qualityChipOptions.length > 0 && (
          <ChipRow
            label={t("videoGenerator.clip.steps")}
            note={profileSteps.fixed
              ? t("videoGenerator.clip.stepsFixed", { profile: profileSteps.label })
              : t("videoGenerator.clip.stepsFloor")}
            noteInline={profileSteps.fixed}
          >
            <ChoiceChips
              ariaLabel={t("videoGenerator.clip.qualitySteps")}
              value={qualityPreset}
              onChange={setQualityPreset}
              disabled={profileSteps.fixed}
              options={qualityChipOptions}
            />
          </ChipRow>
        )}
        <ChipRow label={t("videoGenerator.clip.duration")}>
          <ChoiceChips
            ariaLabel={t("videoGenerator.clip.duration")}
            value={durationPreset}
            onChange={setDurationPreset}
            options={chipOptions(Object.entries(durationPresets))}
          />
        </ChipRow>
        <ChipRow label={t("videoGenerator.clip.motion")} note={promptControls.motion.note} noteInline={!promptControls.motion.active}>
          <ChoiceChips
            ariaLabel={t("videoGenerator.clip.motion")}
            value={motionPreset}
            onChange={setMotionPreset}
            disabled={!promptControls.motion.active}
            options={chipOptions(Object.entries(MOTION_PRESETS))}
          />
        </ChipRow>
        {isCog && !MODEL_OPTIONS[model]?.canvas ? (
          <Hint>{t("videoGenerator.clip.cogFixed", { width: computedParams.width, height: computedParams.height })}</Hint>
        ) : (
          <>
            <ChipRow label={t("videoGenerator.clip.aspect")}>
              <ChoiceChips
                ariaLabel={t("videoGenerator.clip.aspectRatio")}
                value={aspectRatio}
                onChange={setAspectRatio}
                options={chipOptions(Object.entries(allowedAspectRatios), false)}
              />
            </ChipRow>
            <ChipRow label={t("videoGenerator.clip.size")} note={t("videoGenerator.clip.renders", { width: computedParams.width, height: computedParams.height })}>
              <ChoiceChips
                ariaLabel={t("videoGenerator.clip.videoSize")}
                value={videoSize}
                onChange={setVideoSize}
                disabled={isLtxModel(model, meta) || isMinimaxModel(model, meta) || !!MODEL_OPTIONS[model]?.canvas}
                options={chipOptions(Object.entries(VIDEO_SIZE_PRESETS))}
              />
            </ChipRow>
          </>
        )}
        <ChipRow label={t("videoGenerator.clip.output")}>
          <ChoiceChips
            ariaLabel={t("videoGenerator.clip.outputQuality")}
            value={qualityTier}
            onChange={setQualityTier}
            options={chipOptions(Object.entries(OUTPUT_QUALITY_TIERS), false)}
          />
        </ChipRow>
      </Section>

      <Section title={t("videoGenerator.finish.title")}>
        <Line>
          <SettingChip
            label={t("videoGenerator.finish.fixAnatomy")}
            on={advancedParams.face_restore}
            note={
              faceRestoreInstalling === "node"
                ? t("videoGenerator.finish.restoreNodeFetching")
                : faceRestoreInstalling
                  ? t("videoGenerator.finish.upscalerInstalling")
                  : undefined
            }
            tooltip={
              faceRestoreAvailable
                ? t("videoGenerator.finish.faceRestore")
                : !faceRestoreNodeAvailable
                  ? t("videoGenerator.finish.nodeMissing")
                  : t("videoGenerator.finish.faceRestoreInstalls", { size: faceRestoreSizeMb })
            }
            onToggle={toggleFaceRestore}
            onSettings={
              faceRestoreNodeAvailable && faceRestoreModelReady === false
                ? () => {
                    setHighlightModelId("codeformer");
                    setVideoModelsModalOpen(true);
                  }
                : undefined
            }
          />
          <SettingChip
            label={t("videoGenerator.finish.upscale")}
            on={postUpscale || qualityTier === "cinema"}
            disabled={qualityTier === "cinema"}
            note={upscalerInstalling ? t("videoGenerator.finish.upscalerInstalling") : undefined}
            tooltip={
              qualityTier === "cinema"
                ? t("videoGenerator.finish.upscaleCinema")
                : upscalerReady === false
                  ? t("videoGenerator.finish.upscaleInstalls", { size: upscalerSizeMb })
                  : t("videoGenerator.finish.upscaleTooltip")
            }
            onToggle={setPostUpscale}
          />
          <SettingChip
            label={t("videoGenerator.finish.pngFrames")}
            on={advancedParams.generate_frames_only}
            tooltip={t("videoGenerator.finish.pngFramesTooltip")}
            onToggle={(next) => setAdvancedParams({ ...advancedParams, generate_frames_only: next })}
          />
          {isCog && (
            <SettingChip
              label="FETA"
              on={fetaOn}
              disabled={qualityTier === "cinema" || highConsistencyMode}
              tooltip={t("videoGenerator.finish.fetaTooltip")}
              onToggle={setFetaEnabled}
            />
          )}
          {isCog && fetaOn && (
            <TextField
              size="small"
              label={t("videoGenerator.finish.fetaWeight")}
              type="number"
              slotProps={{ htmlInput: { step: 0.1, min: 0.1, max: 3.0 } }}
              value={fetaWeight}
              onChange={(e) => setFetaWeight(Number(e.target.value))}
              sx={{ width: 110 }}
            />
          )}
        </Line>
        {modelCaps?.audio_in && !lipSyncActive && inputMode !== "references" && audioPicker}
        <Line>
          <Tooltip
            arrow
            title={computedParams.seed != null ? t("videoGenerator.finish.seedFixed", { seed: computedParams.seed }) : ""}
          >
            <TextField
              size="small"
              label={t("videoGenerator.finish.seed")}
              placeholder={t("videoGenerator.finish.seedRandom")}
              value={advancedParams.seed ?? ""}
              slotProps={{ htmlInput: { inputMode: "numeric" }, inputLabel: { shrink: true } }}
              onChange={(e) => {
                const digits = e.target.value.replace(/\D/g, "").slice(0, String(MAX_SEED).length);
                setAdvancedParams((prev) => ({ ...prev, seed: digits }));
              }}
              sx={{ width: 140 }}
            />
          </Tooltip>
          {speedChoice.active && !lipSyncActive && (
            <FormControl size="small" className="grow">
              <InputLabel>{t("videoGenerator.finish.speedProfile")}</InputLabel>
              <Select
                value={speedChoice.active}
                onChange={(e) => pickSpeed(e.target.value)}
                label={t("videoGenerator.finish.speedProfile")}
              >
                {speedChoice.options.map((o) => (
                  // A Select reports no change when the shown profile is picked. While that one
                  // stands in for a profile that is not installed, picking it is a choice too.
                  <MenuItem key={o.key} value={o.key} onClick={o.key === speedChoice.active ? () => pickSpeed(o.key) : undefined}>
                    {o.installed ? o.label : `${o.label} · ${t("videoGenerator.tiles.notInstalled")}`}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>
          )}
        </Line>
        {speedChoice.blocked && !lipSyncActive && (
          <Line>
            <Hint sx={{ color: "warning.main" }}>
              {t("videoGenerator.finish.speedNotInstalled", {
                wanted: speedChoice.blocked.label,
                used: speedChoice.options.find((o) => o.key === speedChoice.active)?.label,
              })}
            </Hint>
            <Button size="small" variant="outlined" onClick={() => installSpeed(speedChoice.blocked)}>
              {t("models.videoModels.installWithSize", { size: speedChoice.blocked.sizeGb })}
            </Button>
          </Line>
        )}
        {computedParams.seed == null && String(advancedParams.seed ?? "").trim() !== "" && (
          <Hint sx={{ color: "warning.main" }}>{t("videoGenerator.finish.seedTooBig", { max: MAX_SEED })}</Hint>
        )}

        {/* Set once and left alone: one level down, closed by default. */}
        <Box>
          <Button
            size="small"
            onClick={toggleMore}
            endIcon={moreOpen ? <ExpandLess fontSize="small" /> : <ExpandMore fontSize="small" />}
            aria-expanded={moreOpen}
            sx={{ textTransform: "none", color: "text.secondary", px: 0.5, minWidth: 0 }}
          >
            {t("videoGenerator.more.title")}
            {!moreOpen && moreChanged && <ChangedDot title={t("videoGenerator.more.changed")} />}
          </Button>
          <Collapse in={moreOpen} unmountOnExit>
            <Box sx={{ display: "flex", flexDirection: "column", gap: 1.25, pt: 1 }}>
              <Line>
                <TextField
                  size="small"
                  label={t("videoGenerator.finish.guidance")}
                  type="number"
                  slotProps={{ htmlInput: { step: 0.5, min: 1, max: 20 } }}
                  value={advancedParams.guidance_scale}
                  disabled={noCfg || lipSyncActive}
                  onChange={(e) => setAdvancedParams({ ...advancedParams, guidance_scale: Number(e.target.value) })}
                  sx={{ width: 110 }}
                />
                <TextField
                  label={t("videoGenerator.finish.framesPerBatch")}
                  type="number"
                  size="small"
                  slotProps={{ htmlInput: { min: 1, max: 8 } }}
                  value={advancedParams.frames_per_batch}
                  onChange={(e) => {
                    const v = Math.max(1, parseInt(e.target.value || "1", 10));
                    setAdvancedParams((prev) => ({ ...prev, frames_per_batch: v }));
                  }}
                  sx={{ width: 130 }}
                />
                <FormControl size="small" className="grow" disabled={!promptControls.style.active}>
                  <InputLabel>{t("videoGenerator.finish.promptStyle")}</InputLabel>
                  <Select value={promptStyle} onChange={(e) => setPromptStyle(e.target.value)} label={t("videoGenerator.finish.promptStyle")}>
                    {Object.entries(PROMPT_STYLES)
                      .filter(([key]) => !offeredStyles || offeredStyles.includes(key))
                      .map(([key, preset]) => (
                        <MenuItem key={key} value={key}>{preset.label}</MenuItem>
                      ))}
                  </Select>
                </FormControl>
              </Line>
              {!promptControls.style.active && <Hint>{promptControls.style.note}.</Hint>}
              {MODEL_OPTIONS[model]?.samplerProfiles && (
                <FormControl size="small" fullWidth>
                  <InputLabel>{t("videoGenerator.finish.samplerProfile")}</InputLabel>
                  <Select
                    value={advancedParams.wan_sampler_profile}
                    onChange={(e) => setAdvancedParams({ ...advancedParams, wan_sampler_profile: e.target.value })}
                    label={t("videoGenerator.finish.samplerProfile")}
                  >
                    {MODEL_OPTIONS[model].samplerProfiles.map((key) => (
                      <MenuItem key={key} value={key}>
                        {WAN5B_SAMPLER_PROFILES[key]?.label || key}
                      </MenuItem>
                    ))}
                  </Select>
                </FormControl>
              )}
              {modelCaps?.style_embeddings?.length > 0 && (
                <FormControl size="small" fullWidth>
                  <InputLabel>{t("videoGenerator.finish.styleEmbedding")}</InputLabel>
                  <Select
                    value={advancedParams.style_embedding || ""}
                    onChange={(e) => setAdvancedParams({ ...advancedParams, style_embedding: e.target.value })}
                    label={t("videoGenerator.finish.styleEmbedding")}
                  >
                    <MenuItem value="">{t("videoGenerator.common.none")}</MenuItem>
                    {modelCaps.style_embeddings.map((emb) => (
                      <MenuItem key={emb.id} value={emb.id}>{emb.label}</MenuItem>
                    ))}
                  </Select>
                </FormControl>
              )}
              <VideoTextEncoderSelect
                encoders={applicableEncoders}
                value={advancedParams.text_encoder}
                onChange={(id) => setAdvancedParams((prev) => ({ ...prev, text_encoder: id }))}
              />
            </Box>
          </Collapse>
        </Box>
      </Section>

      {/* A lip-sync clip renders with the settings beside its switch. */}
      {!lipSyncActive && (
        <VideoGenEffectiveSettings
          model={model}
          computedParams={computedParams}
          capabilities={modelCaps}
          cinematicKeyframe={cinematicKeyframe}
          selectedSubjectIds={selectedSubjectIds}
          keyframeModel={keyframeModel}
          faceRestore={advancedParams.face_restore}
        />
      )}
      <GpuGateBanner gpuBusy={gpuBusy} blockReason={blockReason} blockDetail={blockDetail} queueMode />
      {showStart && (
        <ActionButton
          kind={canQueue ? "primary" : "neutral"}
          onClick={handleGenerate}
          loading={isGenerating}
          disabled={!canQueue || controlsDisabled}
          sx={{ height: 36, alignSelf: "flex-start" }}
        >
          {t("videoGenerator.mode.addToQueue")}
        </ActionButton>
      )}
    </Box>
  );
}

export default memo(VideoSettingsCard);
