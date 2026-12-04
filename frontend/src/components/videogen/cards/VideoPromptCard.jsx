// The Video Gen Prompt card: what to make. Text prompts, start and end frames
// or a reference board, the look, and the preview of what will be sent. The
// prompt box takes the card's free height.

import React, { memo } from "react";
import {
  Box,
  Typography,
  TextField,
  IconButton,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  CircularProgress,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
} from "@mui/material";
import { SettingChip, Hint } from "../../settings/ui";
import { isMinimaxModel } from "../../../constants/videoGeneratorPresets";
import { previewLabel } from "../../../utils/videoPreviewPrompts";
import ReferenceBoard from "../ReferenceBoard";
import FrameSlot from "../FrameSlot";
import PromptWandButton from "../../common/PromptWandButton";
import { rewriteVideoPrompts } from "../../../api/promptWandService";
import {
  Close as CloseIcon,
  InfoOutlined,
  ListAlt as PreviewIcon,
  PhotoLibraryOutlined as GalleryIcon,
} from "@mui/icons-material";
import { Trans } from "../../../i18n";
import { composeCardSx } from "../videoGenPage";
import { useUiTranslation } from "../../../i18n";

// The prompt box grows into the card's free height; the visible textarea (not
// the hidden one MUI measures rows with) fills the box and scrolls inside it.
const fillFieldSx = {
  flex: 1,
  minHeight: 96,
  "& .MuiInputBase-root": { height: "100%", alignItems: "flex-start" },
  "& textarea:not([aria-hidden])": { height: "100% !important", overflowY: "auto !important" },
};

const shrinkLabel = { inputLabel: { shrink: true } };

// The wand's words for a motion prompt (layoutCommon.promptWand.*).
const MOTION_WAND_LABELS = {
  rewrite: "layoutCommon.promptWand.rewriteMotion",
  detail: "layoutCommon.promptWand.detailMotion",
  detailHelp: "layoutCommon.promptWand.detailMotionHelp",
  shorterHelp: "layoutCommon.promptWand.shorterMotionHelp",
  cinematic: "layoutCommon.promptWand.cinematicMotion",
  cinematicHelp: "layoutCommon.promptWand.cinematicMotionHelp",
};

function VideoPromptCard({
  applyPromptPreset,
  controlsDisabled,
  dragActive,
  endFrame,
  endFrameModes,
  enhancePrompt,
  fetchPromptPreview,
  fidelityMode,
  fileInputRef,
  handleDragLeave,
  handleDragOver,
  handleDrop,
  handleEndFrameUpload,
  handleFileUpload,
  inputMode,
  insertPromptTag,
  isUploading,
  isUploadingEndFrame,
  lookAndFeel,
  model,
  modelCaps,
  modelMeta,
  negativePrompt,
  openGallery,
  parsedPrompts,
  previewCounts,
  previewEnhanceOff,
  previewEnhanced,
  previewLoading,
  previewVerbatim,
  promptGallery,
  promptInputRef,
  promptPresets,
  promptStyle,
  promptsText,
  refBoard,
  refFit,
  refLimits,
  refModelIds,
  refProblems,
  removeSelectedImage,
  selectedImages,
  selectedPromptPreset,
  setEndFrame,
  setEnhancePrompt,
  setError,
  setFidelityMode,
  setInputMode,
  setLookAndFeel,
  setNegativePrompt,
  setPreviewEnhanced,
  setPromptsText,
  setRefBoard,
  setShowPreview,
  showPreview,
  storyboardMode,
  storyboardShots,
  verbatimPrompts,
}) {
  const { t } = useUiTranslation();
  // A model that samples without CFG never reads a negative prompt.
  const negativeUnused = modelCaps?.cfg === false || isMinimaxModel(model, modelMeta[model]);
  const promptCount = inputMode === "text" ? parsedPrompts.length : promptsText.trim().length;

  // The count or the rule for what was typed, on the line under the prompt.
  const promptNote =
    inputMode === "references"
      ? enhancePrompt
        ? t("videoGenerator.prompt.referencesHelp")
        : t("videoGenerator.prompt.referencesHelpVerbatim")
      : inputMode === "text"
        ? storyboardMode
          ? t("videoGenerator.prompt.storyboardHelp", { count: storyboardShots })
          : parsedPrompts.length > 1
            ? t("videoGenerator.prompt.clipsHelp", { count: parsedPrompts.length })
            : ""
        : "";

  // Only an end frame, on a model that renders toward it: the prompt describes that picture.
  const endFrameOnly = selectedImages.length === 0 && Boolean(endFrame) && endFrameModes.includes("l2v");

  const promptField =
    inputMode === "references" ? (
      <TextField
        label={t("videoGenerator.prompt.describeVideo")}
        multiline
        minRows={3}
        value={promptsText}
        onChange={(e) => setPromptsText(e.target.value)}
        inputRef={promptInputRef}
        placeholder={t("videoGenerator.prompt.referencesPlaceholder")}
        fullWidth
        size="small"
        slotProps={shrinkLabel}
        sx={fillFieldSx}
      />
    ) : inputMode === "text" ? (
      <TextField
        label={storyboardMode ? t("videoGenerator.prompt.storyboardConcept") : t("videoGenerator.prompt.whatToSee")}
        multiline
        minRows={3}
        value={promptsText}
        onChange={(e) => setPromptsText(e.target.value)}
        placeholder={storyboardMode ? t("videoGenerator.prompt.storyboardPlaceholder") : t("videoGenerator.prompt.textPlaceholder")}
        fullWidth
        size="small"
        slotProps={shrinkLabel}
        sx={fillFieldSx}
      />
    ) : (
      <TextField
        label={endFrameOnly
          ? t("videoGenerator.prompt.describeEndFrame")
          : t("videoGenerator.prompt.describeMotion")}
        multiline
        minRows={2}
        value={promptsText}
        onChange={(e) => setPromptsText(e.target.value)}
        placeholder={t("videoGenerator.prompt.motionPlaceholder")}
        fullWidth
        size="small"
        slotProps={shrinkLabel}
        sx={{ ...fillFieldSx, minHeight: 72 }}
      />
    );

  return (
    <Box sx={{ ...composeCardSx(controlsDisabled), gap: 1.25, p: 1.5, flex: 1, minHeight: 0 }}>
      {/* Input: one compact row. */}
      <ToggleButtonGroup
        size="small"
        exclusive
        fullWidth
        value={inputMode}
        onChange={(e, mode) => mode && setInputMode(mode)}
        aria-label={t("videoGenerator.prompt.inputMode")}
        sx={{ flexShrink: 0, "& .MuiToggleButton-root": { textTransform: "none", py: 0.4, fontSize: "0.78rem", lineHeight: 1.2 } }}
      >
        <ToggleButton value="text">{t("videoGenerator.prompt.modeText")}</ToggleButton>
        <ToggleButton value="image">{t("videoGenerator.prompt.modeImage")}</ToggleButton>
        {refModelIds.length > 0 && (
          <ToggleButton value="references" title={t("videoGenerator.prompt.modeReferencesTooltip")}>
            {t("videoGenerator.prompt.modeReferences")}
          </ToggleButton>
        )}
      </ToggleButtonGroup>

      {inputMode === "text" && promptPresets.length > 0 && (
        <Box sx={{ display: "flex", alignItems: "center", gap: 0.5, flexShrink: 0 }}>
          <FormControl size="small" fullWidth>
            <InputLabel>{t("videoGenerator.prompt.promptPreset")}</InputLabel>
            <Select
              value={selectedPromptPreset}
              onChange={(e) => applyPromptPreset(e.target.value)}
              label={t("videoGenerator.prompt.promptPreset")}
            >
              <MenuItem value="">{t("videoGenerator.common.none")}</MenuItem>
              {promptPresets.map((p) => (
                <MenuItem key={p.slug} value={p.slug}>
                  {p.title}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
          {promptGallery?.source?.url && (
            <Tooltip
              arrow
              title={
                <Trans
                  i18nKey="videoGenerator.prompt.galleryHint"
                  components={{ galleryLink: <a href={promptGallery.source.url} target="_blank" rel="noreferrer noopener" style={{ color: "inherit" }} /> }}
                />
              }
            >
              <InfoOutlined fontSize="small" sx={{ color: "text.secondary", flexShrink: 0 }} />
            </Tooltip>
          )}
        </Box>
      )}

      {inputMode === "references" && (
        <Box sx={{ flexShrink: 0 }}>
          <ReferenceBoard
            value={refBoard}
            onChange={setRefBoard}
            limits={refLimits}
            fit={refFit}
            onInsertTag={insertPromptTag}
            onError={setError}
          />
        </Box>
      )}

      {/* Start and end frames. */}
      {inputMode === "image" && (
        <Box sx={{ flexShrink: 0, display: "flex", flexDirection: "column", gap: 1 }}>
          <Box sx={{ display: "flex", gap: 0.75, alignItems: "stretch" }}>
            <Box
              onDragOver={handleDragOver}
              onDragLeave={handleDragLeave}
              onDrop={handleDrop}
              onClick={() => fileInputRef.current?.click()}
              sx={{
                flex: 1,
                border: "2px dashed",
                borderColor: dragActive ? "primary.main" : "divider",
                borderRadius: "8px",
                px: 1.5,
                py: 1,
                textAlign: "center",
                bgcolor: dragActive ? "action.hover" : "transparent",
                cursor: "pointer",
              }}
            >
              {isUploading ? (
                <CircularProgress size={22} />
              ) : (
                <Typography variant="body2" sx={{ color: "text.secondary" }}>
                  {t("videoGenerator.prompt.dropImages")}
                </Typography>
              )}
            </Box>
            <Tooltip arrow title={t("videoGenerator.prompt.selectFromGallery")}>
              <IconButton onClick={openGallery} aria-label={t("videoGenerator.prompt.selectFromGallery")} sx={{ borderRadius: "8px", border: "1px solid", borderColor: "divider" }}>
                <GalleryIcon fontSize="small" />
              </IconButton>
            </Tooltip>
          </Box>
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept="image/*"
            style={{ display: "none" }}
            onChange={(e) => {
              if (e.target.files && e.target.files.length > 0) {
                handleFileUpload(Array.from(e.target.files));
                e.target.value = "";
              }
            }}
          />
          {selectedImages.length > 0 && (
            <Box sx={{ display: "flex", gap: 1, flexWrap: "wrap" }}>
              {selectedImages.map((img) => (
                <Box key={img.id} sx={{ position: "relative", width: 64, height: 64, borderRadius: "6px", overflow: "hidden" }}>
                  <Box component="img" src={img.thumbnailUrl} alt={img.name} sx={{ width: "100%", height: "100%", objectFit: "cover" }} />
                  <IconButton
                    size="small"
                    onClick={() => removeSelectedImage(img.id)}
                    sx={{ position: "absolute", top: 2, right: 2, bgcolor: "rgba(0,0,0,0.6)", color: "white", p: 0.25 }}
                  >
                    <CloseIcon sx={{ fontSize: 14 }} />
                  </IconButton>
                </Box>
              ))}
            </Box>
          )}
          {endFrameModes.length > 0 && (
            <FrameSlot
              label={t("videoGenerator.prompt.endFrame")}
              frameName={t("videoGenerator.prompt.endFrameName")}
              value={endFrame}
              onChange={setEndFrame}
              onUploadFile={handleEndFrameUpload}
              uploading={isUploadingEndFrame}
              hint={endFrameModes.includes("l2v")
                ? t("videoGenerator.prompt.endFrameHintL2v")
                : t("videoGenerator.prompt.endFrameHint")}
            />
          )}
        </Box>
      )}

      {promptField}

      {/* One line under the prompt: what was typed, and the prompt tools. */}
      <Box sx={{ display: "flex", alignItems: "center", flexWrap: "wrap", columnGap: 0.75, rowGap: 0.5, mt: -0.25, flexShrink: 0 }}>
        {promptNote && <Hint sx={{ flex: "1 1 100%" }}>{promptNote}</Hint>}
        <SettingChip
          label={t("videoGenerator.prompt.exactText")}
          on={fidelityMode}
          tooltip={t("videoGenerator.prompt.exactTextTooltip")}
          onToggle={(next) => {
            setFidelityMode(next);
            setPreviewEnhanced("");
            setShowPreview(false);
          }}
        />
        <SettingChip
          label={t("videoGenerator.prompt.enhance")}
          on={enhancePrompt}
          note={enhancePrompt && verbatimPrompts && inputMode !== "references" ? t("videoGenerator.prompt.enhanceSkipped") : undefined}
          tooltip={verbatimPrompts && inputMode !== "references"
            ? t("videoGenerator.prompt.enhanceVerbatim")
            : t("videoGenerator.prompt.enhanceTooltip")}
          onToggle={setEnhancePrompt}
        />
        <Box sx={{ flex: 1 }} />
        {/* /batch-video/rewrite-prompt: the Video Director's rewrite, written
            into the box; the render sends the box as it is. Text mode rewrites
            scenes. Image mode rewrites the motion only (what moves, the camera),
            since the start frame already holds the scene; an end-frame-only
            prompt describes a picture, so it gets no wand. References keep
            their board tags as typed. */}
        {(inputMode === "text" || (inputMode === "image" && !endFrameOnly)) && (
          <PromptWandButton
            value={promptsText}
            onChange={(next) => {
              setPromptsText(next);
              setPreviewEnhanced("");
              setShowPreview(false);
            }}
            perLine={inputMode === "text" && !storyboardMode}
            labels={inputMode === "image" ? MOTION_WAND_LABELS : undefined}
            rewrite={(prompts, opts) => rewriteVideoPrompts(prompts, {
              // The render appends the look to each line; the rewrite honors it
              // as style so the box does not get it twice.
              style: [promptStyle, lookAndFeel.trim()].filter(Boolean).join(", "),
              motion: inputMode === "image",
              ...opts,
            })}
          />
        )}
        <Tooltip arrow title={t("videoGenerator.prompt.previewEnhanced")}>
          <span>
            <IconButton
              size="small"
              onClick={fetchPromptPreview}
              disabled={previewLoading || !(promptCount > 0)}
              aria-label={t("videoGenerator.prompt.previewEnhanced")}
            >
              {previewLoading ? <CircularProgress size={16} /> : <PreviewIcon fontSize="small" />}
            </IconButton>
          </span>
        </Tooltip>
      </Box>

      {inputMode === "references" && refProblems.length > 0 && (refBoard.images.length + refBoard.videos.length + refBoard.audios.length) > 0 && (
        <Hint sx={{ color: "warning.main" }}>{refProblems.join(" ")}</Hint>
      )}

      <TextField
        label={t("videoGenerator.prompt.lookAndFeel")}
        multiline
        minRows={1}
        maxRows={4}
        value={lookAndFeel}
        onChange={(e) => setLookAndFeel(e.target.value)}
        placeholder={t("videoGenerator.prompt.lookAndFeelPlaceholder")}
        title={lookAndFeel.trim() ? t("videoGenerator.prompt.appendedTo", { count: parsedPrompts.length || 0 }) : t("videoGenerator.prompt.lookAndFeelHelp")}
        fullWidth
        size="small"
        slotProps={shrinkLabel}
        sx={{ flexShrink: 0 }}
      />
      {/* Shown only for models that read a negative prompt. */}
      {!negativeUnused && (
        <TextField
          label={t("videoGenerator.prompt.negative")}
          multiline
          minRows={1}
          maxRows={3}
          value={negativePrompt}
          onChange={(e) => setNegativePrompt(e.target.value)}
          placeholder={t("videoGenerator.prompt.negativePlaceholder")}
          fullWidth
          size="small"
          slotProps={shrinkLabel}
          sx={{ flexShrink: 0 }}
        />
      )}
      {showPreview && previewEnhanced && (
        <TextField
          label={previewLabel({
            shown: previewCounts.shown,
            total: previewCounts.total,
            verbatim: previewVerbatim,
            enhanceOff: previewEnhanceOff,
            storyboard: previewCounts.storyboard,
          })}
          value={previewEnhanced}
          multiline
          minRows={2}
          maxRows={8}
          fullWidth
          size="small"
          slotProps={{ input: { readOnly: true } }}
          sx={{ flexShrink: 0 }}
        />
      )}
    </Box>
  );
}

export default memo(VideoPromptCard);
