// The Image Gen Settings card: model, quality, style, size, count, steps,
// guidance, seed and prompt enhancement in view; text encoders, workers and
// thumbnails under More options. Explanations sit in tooltips.

import React, { memo, useState } from "react";
import {
  Box,
  Typography,
  Button,
  TextField,
  Chip,
  Alert,
  Collapse,
  FormControl,
  IconButton,
  InputLabel,
  Select,
  MenuItem,
  Slider,
  Stack,
  Tooltip,
} from '@mui/material';
import {
  ExpandMore,
  ExpandLess,
  InfoOutlined,
  Tune as ManageModelsIcon,
} from '@mui/icons-material';
import { SettingChip } from '../../settings/ui';
import ChangedDot from '../../settings/ui/ChangedDot';
import {
  QWEN_IMAGE_21_GUIDANCE_MAX,
  MOSS_IMAGE_GUIDANCE_MAX,
  FLUX3_KLEIN_GUIDANCE,
  H3_STILL_GUIDANCE,
  ZIMAGE_GUIDANCE,
  MAX_QUANTITY,
  IMAGE_MAX_SEED,
  DEFAULT_MAX_WORKERS,
  parseImageSeed,
  clampQuantity,
} from '../../../utils/batchImageSettings';
import { triggerWordsNeeded, triggerWordsOf } from '../../../utils/loraTriggerWords';
import { useUiTranslation } from '../../../i18n';

// Whether More options is open; kept per browser.
const MORE_KEY = 'imageGenMoreOptions';
const readMoreOpen = () => {
  try {
    return localStorage.getItem(MORE_KEY) === 'open';
  } catch {
    return false;
  }
};

const infoSx = { fontSize: 15, color: 'text.secondary', verticalAlign: 'middle', ml: 0.5 };

/** A slider with its label and value on one line above it, and its explanation on an info mark. */
const CompactSlider = ({ label, help, ...slider }) => (
  <Box sx={{ minWidth: 0 }}>
    <Typography variant="caption" component="div" sx={{ color: 'text.secondary', lineHeight: 1.4 }}>
      {label}
      {help && (
        <Tooltip title={help} arrow>
          <InfoOutlined sx={infoSx} />
        </Tooltip>
      )}
    </Typography>
    <Slider size="small" {...slider} sx={{ py: 1, mt: 0.25 }} />
  </Box>
);

function ImageSettingsCard({
  adaptersUnused,
  addTriggerWords,
  applicableAdapters,
  autoEnhance,
  autoControlsNote,
  autoModelLabel,
  batchItems,
  castLocked,
  castLockedNote,
  comfyStills,
  dimensionPresets,
  directorEnabled,
  effectiveWorkers,
  encoderSlots,
  family,
  handleModelChange,
  handleQualityPresetChange,
  highResOkPixels,
  inputMode,
  installButton,
  installName,
  installNeed,
  installSizeGb,
  isFlux,
  isFlux3Klein,
  isH3Still,
  isModernDit,
  isMossImage,
  isQwenImage21,
  isZimage,
  lookAndFeel,
  modelOptions,
  notInstalledAdapterCount,
  oneAtATime,
  oneAtATimeNote,
  openModels,
  otherModelAdapterCount,
  params,
  prosePrompts,
  qualityPresets,
  quantity,
  seedText,
  selectedAdapters,
  selectedEncoders,
  setAutoEnhance,
  setDirectorEnabled,
  setParams,
  setQuantity,
  setSeedText,
  setSelectedAdapters,
  setSelectedEncoders,
  styleOptions,
  triggerTarget,
  unavailableModels,
  unusedNegAnat,
}) {
  const { t } = useUiTranslation();
  const [moreOpen, setMoreOpen] = useState(readMoreOpen);
  const toggleMore = () => {
    const next = !moreOpen;
    setMoreOpen(next);
    try {
      localStorage.setItem(MORE_KEY, next ? 'open' : 'closed');
    } catch {
      // Still opens for this visit.
    }
  };

  if (inputMode === 'blueprint') {
    return (
      <Box sx={{ p: 1.5 }}>
        <Typography variant="body2" sx={{ color: "text.secondary" }}>
          {t("imagesBatch.cards.noSettings")}
        </Typography>
      </Box>
    );
  }

  const guidanceHelp = castLocked
    ? castLockedNote
    : isZimage
      ? t('imagesBatch.guidance.zimageHelp')
      : isQwenImage21
        ? t('imagesBatch.guidance.qwenHelp')
        : isFlux3Klein
          ? t('imagesBatch.guidance.flux3KleinHelp')
          : isH3Still
            ? t('imagesBatch.guidance.h3StillHelp')
            : isMossImage
              ? t('imagesBatch.guidance.mossHelp')
              : family === 'auto'
                ? t('imagesBatch.guidance.autoHelp')
                : '';
  // Something under More options differs from what a fresh page sends.
  const moreChanged =
    encoderSlots.some((group) => group.encoders.some((e) => e.id === selectedEncoders[group.slot])) ||
    (!oneAtATime && params.max_workers !== DEFAULT_MAX_WORKERS) ||
    params.generate_thumbnails === false;
  const seed = parseImageSeed(seedText);
  const seedTooLarge = seed == null && !!seedText.trim();
  // A LoRA that reaches the render: the backend then sends prompts as typed
  // and skips the chat-model rewrite (batch_image_generator director pass),
  // so the chips must not read as if the rewrite still ran.
  const lorasOn = !adaptersUnused && selectedAdapters.some((id) => applicableAdapters.some((a) => a.id === id));
  // On a prose model the rewrite is all that Enhance does for the realistic
  // style; other styles still get their one style sentence.
  const enhanceIdle = lorasOn && prosePrompts && params.style === 'realistic';
  const enhanceHelp = !autoEnhance
    ? t('imagesBatch.enhance.off')
    : lorasOn && prosePrompts
      ? (params.style === 'realistic'
        ? t('imagesBatch.enhance.proseLoras')
        : t('imagesBatch.enhance.proseStyleLoras', { style: params.style }))
    : prosePrompts
      ? (params.style === 'realistic'
        ? t('imagesBatch.enhance.prose')
        : t('imagesBatch.enhance.proseStyle', { style: params.style }))
      : unusedNegAnat
        ? t('imagesBatch.enhance.tagsNoNegative')
        : t('imagesBatch.enhance.tags');

  return (
    <Box sx={{ p: 1.5, display: 'flex', flexDirection: 'column', gap: 1.5 }}>
      {/* Model and quality. Managing models is the mark beside the model. */}
      <Box sx={{ display: 'grid', gridTemplateColumns: 'minmax(0, 3fr) auto minmax(0, 2fr)', gap: 1, alignItems: 'center' }}>
        <FormControl fullWidth size="small">
          <InputLabel>{t('imagesBatch.advanced.model')}</InputLabel>
          <Select
            value={params.model}
            label={t('imagesBatch.advanced.model')}
            onChange={(e) => handleModelChange(e.target.value)}
            renderValue={(v) => modelOptions.find((option) => option.value === v)?.label ?? v}
          >
            {modelOptions.map(option => (
              <MenuItem key={option.value} value={option.value}>
                <Box>
                  <Typography variant="body2">{option.label}</Typography>
                  <Typography variant="caption" sx={{ color: "text.secondary" }}>
                    {option.description}
                  </Typography>
                </Box>
              </MenuItem>
            ))}
          </Select>
        </FormControl>
        <Tooltip title={t('imagesBatch.current.manageModels')} arrow>
          <IconButton size="small" onClick={() => openModels()} aria-label={t('imagesBatch.current.manageModels')}>
            <ManageModelsIcon fontSize="small" />
          </IconButton>
        </Tooltip>
        <FormControl fullWidth size="small">
          <InputLabel>{t('imagesBatch.advanced.qualityPreset')}</InputLabel>
          <Select
            value={params.quality_preset}
            label={t('imagesBatch.advanced.qualityPreset')}
            onChange={(e) => handleQualityPresetChange(e.target.value)}
            disabled={castLocked}
            renderValue={(v) => qualityPresets.find((option) => option.value === v)?.label ?? v}
          >
            {qualityPresets.map(option => (
              <MenuItem key={option.value} value={option.value}>
                <Box>
                  <Typography variant="body2">{option.label}</Typography>
                  <Typography variant="caption" sx={{ color: "text.secondary" }}>
                    {option.description}
                  </Typography>
                </Box>
              </MenuItem>
            ))}
          </Select>
        </FormControl>
      </Box>
      {/* On Auto the presets, steps and guidance are those of the model Auto
          renders with; this says which, and when prompts can land on another one. */}
      {autoControlsNote && (
        <Typography variant="caption" sx={{ color: "text.secondary", mt: -1 }}>
          {autoControlsNote}
        </Typography>
      )}

      {installNeed && (
        <Alert severity={installNeed.blocks ? 'warning' : 'info'} action={installButton} sx={{ borderRadius: 1, py: 0 }}>
          {installNeed.blocks
            ? installSizeGb
              ? t('imagesBatch.install.notInstalledSized', { model: installName, size: installSizeGb })
              : t('imagesBatch.install.notInstalled', { model: installName })
            : installSizeGb
              ? t('imagesBatch.install.noModelSized', { model: installName, size: installSizeGb })
              : t('imagesBatch.install.noModel', { model: installName })}
        </Alert>
      )}

      {/* Models this machine cannot run: a count, with the reasons on hover. */}
      {unavailableModels.length > 0 && (
        <Tooltip
          arrow
          title={
            <Box>
              {unavailableModels.map((m) => (
                <Typography key={m.id} variant="caption" component="div" sx={{ mb: 0.5 }}>
                  • {m.label} — {m.reason}
                </Typography>
              ))}
            </Box>
          }
        >
          <Typography
            variant="caption"
            onClick={() => openModels()}
            sx={{ color: 'text.secondary', cursor: 'pointer', alignSelf: 'flex-start', mt: -1, '&:hover': { textDecoration: 'underline' } }}
          >
            {t('imagesBatch.advanced.unavailableCount', { count: unavailableModels.length })}
          </Typography>
        </Tooltip>
      )}

      {/* Style, size and how many. */}
      <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(110px, 1fr))', gap: 1 }}>
        <FormControl fullWidth size="small">
          <InputLabel>{t('imagesBatch.advanced.style')}</InputLabel>
          <Select
            value={params.style}
            label={t('imagesBatch.advanced.style')}
            onChange={(e) => setParams({ ...params, style: e.target.value })}
          >
            {styleOptions.map(option => (
              <MenuItem key={option.value} value={option.value}>
                {option.label}
              </MenuItem>
            ))}
          </Select>
        </FormControl>
        <FormControl fullWidth size="small">
          <InputLabel>{t('imagesBatch.dimensions.title')}</InputLabel>
          <Select
            value={`${params.width}x${params.height}`}
            label={t('imagesBatch.dimensions.title')}
            onChange={(e) => {
              const [width, height] = e.target.value.split('x').map(Number);
              setParams({ ...params, width, height });
            }}
            renderValue={(v) => {
              const match = dimensionPresets.find((p) => `${p.width}x${p.height}` === v);
              return match ? match.label : v;
            }}
          >
            {!dimensionPresets.some((p) => p.width === params.width && p.height === params.height) && (
              <MenuItem value={`${params.width}x${params.height}`}>
                {t('imagesBatch.dimensions.custom', { width: params.width, height: params.height })}
              </MenuItem>
            )}
            {dimensionPresets.map(preset => (
              <MenuItem key={`${preset.width}x${preset.height}`} value={`${preset.width}x${preset.height}`}>
                {preset.label}
              </MenuItem>
            ))}
          </Select>
        </FormControl>
        <TextField
          fullWidth
          size="small"
          label={t('imagesBatch.advanced.quantity')}
          type="number"
          value={quantity}
          onChange={(e) => setQuantity(clampQuantity(e.target.value))}
          slotProps={{ htmlInput: { min: 1, max: MAX_QUANTITY } }}
        />
      </Box>
      {(comfyStills || isModernDit)
        && (params.width * params.height > Math.max(1024 * 1024, highResOkPixels || 0)) && (
        <Typography variant="caption" sx={{ color: "warning.main", mt: -1 }}>
          {t('imagesBatch.dimensions.highResWarning')}
        </Typography>
      )}

      {/* Steps and guidance side by side. */}
      <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))', columnGap: 2.5 }}>
        <CompactSlider
          label={castLocked
            ? t('imagesBatch.steps.cast')
            : isFlux
              ? t('imagesBatch.steps.flux', { steps: params.steps })
              : t('imagesBatch.steps.value', { steps: params.steps })}
          help={castLocked ? castLockedNote : ''}
          value={params.steps}
          onChange={(e, value) => setParams({ ...params, steps: value, steps_explicit: true })}
          disabled={castLocked}
          min={1}
          max={100}
          step={1}
          marks={[{ value: 8 }, { value: 20 }, { value: 28 }, { value: 50 }]}
          valueLabelDisplay="auto"
        />
        {/* Z-Image is CFG-free: there is NO valid non-zero guidance. Any other value
            produces washed-out, over-cooked output, so the control is disabled rather
            than left free to drift off the only correct setting. On Auto `family`
            is the model Auto renders with; it is 'auto' only while that is
            unknown, and then the slider stays editable. */}
        <CompactSlider
          label={castLocked
            ? t('imagesBatch.guidance.cast')
            : isZimage
              ? t('imagesBatch.guidance.zimage')
              : isFlux
                ? t('imagesBatch.guidance.flux', { guidance: params.guidance })
                : t('imagesBatch.guidance.scale', { guidance: params.guidance })}
          help={guidanceHelp}
          value={isZimage ? ZIMAGE_GUIDANCE : isFlux3Klein ? FLUX3_KLEIN_GUIDANCE : isH3Still ? H3_STILL_GUIDANCE : params.guidance}
          onChange={(e, value) => setParams({ ...params, guidance: value })}
          min={0}
          max={isFlux ? 6 : isQwenImage21 ? QWEN_IMAGE_21_GUIDANCE_MAX : isMossImage ? MOSS_IMAGE_GUIDANCE_MAX : 20}
          step={0.5}
          disabled={isZimage || isFlux3Klein || isH3Still || castLocked}
          valueLabelDisplay="auto"
        />
      </Box>

      {/* Seed and how the prompt is written before rendering. */}
      <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 1 }}>
        <Tooltip arrow title={seed != null ? t('imagesBatch.seed.fixed', { seed }) : t('imagesBatch.seed.blank')}>
          <TextField
            size="small"
            label={t('imagesBatch.seed.label')}
            placeholder={t('imagesBatch.seed.placeholder')}
            value={seedText}
            error={seedTooLarge}
            slotProps={{ htmlInput: { inputMode: 'numeric' }, inputLabel: { shrink: true } }}
            onChange={(e) => setSeedText(e.target.value.replace(/\D/g, '').slice(0, String(IMAGE_MAX_SEED).length))}
            sx={{ width: 150 }}
          />
        </Tooltip>
        {/* auto_enhance picks the prompt-enhancement rung at render time
            (stills_policy.resolve_enhance_mode): a chat-model prose rewrite
            for a natural-language model, tag stuffing for a tag-style one.
            It never touches steps, guidance or size. */}
        <SettingChip
          label={t('imagesBatch.enhance.label')}
          on={autoEnhance && !enhanceIdle}
          disabled={autoEnhance && enhanceIdle}
          note={autoEnhance && enhanceIdle ? t('imagesBatch.enhance.notWithLoras') : undefined}
          tooltip={enhanceHelp}
          onToggle={setAutoEnhance}
        />
        {/* director_mode: stills_policy picks the chat-model rewrite for every
            prompt, whatever the model's default enhancement would be. */}
        <SettingChip
          label={t('imagesBatch.director.rewrite')}
          on={directorEnabled && !lorasOn}
          disabled={directorEnabled && lorasOn}
          note={directorEnabled && lorasOn ? t('imagesBatch.enhance.notWithLoras') : undefined}
          tooltip={lorasOn ? t('imagesBatch.director.rewriteNotWithLoras') : t('imagesBatch.director.rewriteTooltip')}
          onToggle={setDirectorEnabled}
        />
      </Box>
      {seedTooLarge && (
        <Typography variant="caption" sx={{ color: 'error.main', mt: -1 }}>
          {t('imagesBatch.seed.tooLarge', { max: IMAGE_MAX_SEED })}
        </Typography>
      )}

      {/* LoRAs that are added but cannot be picked here still get a line, so
          the list never just goes missing. */}
      {(otherModelAdapterCount > 0 || notInstalledAdapterCount > 0) && (
        <Box>
          {applicableAdapters.length === 0 && otherModelAdapterCount > 0 && (
            <Typography variant="caption" sx={{ color: "text.secondary", display: 'block' }}>
              {t('imagesBatch.advanced.lorasForOtherModels', {
                count: otherModelAdapterCount,
                model: (params.model === 'auto' && autoModelLabel) || modelOptions.find((m) => m.value === params.model)?.label || params.model,
              })}
            </Typography>
          )}
          {notInstalledAdapterCount > 0 && (
            <Typography variant="caption" sx={{ color: "text.secondary", display: 'block' }}>
              {t('imagesBatch.advanced.lorasNotInstalled', { count: notInstalledAdapterCount })}{' '}
              <Button
                size="small"
                variant="text"
                onClick={() => openModels()}
                sx={{ textTransform: 'none', minWidth: 0, py: 0, verticalAlign: 'baseline' }}
              >
                {t('imagesBatch.current.manageModels')}
              </Button>
            </Typography>
          )}
        </Box>
      )}

      {applicableAdapters.length > 0 && (
        <Box>
          <Typography variant="caption" sx={{ color: "text.secondary", display: 'block', mb: 0.5 }}>
            {t('imagesBatch.advanced.yourLoras')}
          </Typography>
          {/* On Auto the list is for the model Auto renders with, and a
              LoRA batch renders every prompt with that model. CSV and
              cast renders send no LoRAs, so nothing is pinned there. */}
          {params.model === 'auto' && autoModelLabel && !adaptersUnused && (
            <Typography variant="caption" sx={{ color: "text.secondary", display: 'block', mb: 0.5 }}>
              {t('imagesBatch.advanced.lorasOnAuto', { model: autoModelLabel })}
            </Typography>
          )}
          {adaptersUnused && (
            <Typography variant="caption" sx={{ color: "text.secondary", display: 'block', mb: 0.5 }}>
              {adaptersUnused === 'csv'
                ? t('imagesBatch.advanced.lorasNotForCsv', { single: t('imagesBatch.input.single'), bulk: t('imagesBatch.input.bulk') })
                : t('imagesBatch.advanced.lorasNotWithCast')}
            </Typography>
          )}
          {/* Chips wrap in a row; a LoRA with trigger words takes a
              line of its own for them and their insert control. */}
          <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5 }}>
            {applicableAdapters.map((a) => {
              // A pick that does not reach this render is not shown as on.
              const on = !adaptersUnused && selectedAdapters.includes(a.id);
              const words = triggerWordsOf(a);
              // Inserting is offered for a LoRA that is on, so the words
              // never reach a render without the LoRA they belong to.
              const canInsert = words.length > 0 && on && !!triggerTarget;
              const needed = canInsert && triggerWordsNeeded(batchItems, words, triggerTarget, lookAndFeel);
              const each = triggerTarget === 'bulk';
              const chip = (
                <Chip
                  key={a.id}
                  label={a.name}
                  size="small"
                  color={on ? 'primary' : 'default'}
                  variant={on ? 'filled' : 'outlined'}
                  disabled={!!adaptersUnused}
                  onClick={() =>
                    setSelectedAdapters((prev) =>
                      prev.includes(a.id) ? prev.filter((id) => id !== a.id) : [...prev, a.id],
                    )
                  }
                />
              );
              if (words.length === 0) return chip;
              return (
                <Box key={a.id} sx={{ flexBasis: '100%', display: 'flex', alignItems: 'center', flexWrap: 'wrap', columnGap: 1, rowGap: 0.25 }}>
                  {chip}
                  <Typography variant="caption" sx={{ color: "text.secondary", overflowWrap: 'anywhere' }}>
                    {t('imagesBatch.advanced.triggerWords', { words: words.join(', ') })}
                  </Typography>
                  {canInsert && (
                    <Button
                      size="small"
                      variant="text"
                      disabled={!needed}
                      onClick={() => addTriggerWords(words)}
                      sx={{ textTransform: 'none', minWidth: 0, py: 0 }}
                    >
                      {needed
                        ? t(each ? 'imagesBatch.advanced.addTriggerWordsEach' : 'imagesBatch.advanced.addTriggerWords')
                        : t(each ? 'imagesBatch.advanced.triggerWordsInEach' : 'imagesBatch.advanced.triggerWordsIn')}
                    </Button>
                  )}
                </Box>
              );
            })}
          </Box>
        </Box>
      )}

      {/* Settings few people change: text encoders, workers, thumbnails. */}
      <Box>
        <Button
          size="small"
          color="inherit"
          onClick={toggleMore}
          endIcon={moreOpen ? <ExpandLess fontSize="small" /> : <ExpandMore fontSize="small" />}
          aria-expanded={moreOpen}
          sx={{ textTransform: 'none', color: 'text.secondary', px: 0.5, minWidth: 0 }}
        >
          {t('imagesBatch.more.title')}
          {!moreOpen && moreChanged && <ChangedDot title={t('imagesBatch.more.changed')} />}
        </Button>
        <Collapse in={moreOpen} unmountOnExit>
          <Stack spacing={1.5} sx={{ pt: 1 }}>
            {encoderSlots.length > 0 && (
              <Box>
                <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap" }}>
                  {encoderSlots.map((group) => (
                    <FormControl key={group.slot} size="small" sx={{ minWidth: 200 }}>
                      <InputLabel>{t('imagesBatch.advanced.textEncoderSlot', { slot: group.label })}</InputLabel>
                      <Select
                        value={
                          group.encoders.some((e) => e.id === selectedEncoders[group.slot])
                            ? selectedEncoders[group.slot]
                            : ''
                        }
                        label={t('imagesBatch.advanced.textEncoderSlot', { slot: group.label })}
                        onChange={(e) =>
                          setSelectedEncoders((prev) => ({ ...prev, [group.slot]: e.target.value }))
                        }
                      >
                        <MenuItem value="">{t('imagesBatch.advanced.shippedEncoder')}</MenuItem>
                        {group.encoders.map((e) => (
                          <MenuItem key={e.id} value={e.id}>
                            {e.name}
                          </MenuItem>
                        ))}
                      </Select>
                    </FormControl>
                  ))}
                  <Tooltip title={t('imagesBatch.advanced.encodersHint')} arrow>
                    <InfoOutlined sx={{ ...infoSx, alignSelf: 'center' }} />
                  </Tooltip>
                </Stack>
              </Box>
            )}
            <Box>
              <CompactSlider
                label={t('imagesBatch.workers.max', { count: effectiveWorkers })}
                value={effectiveWorkers}
                onChange={(e, value) => setParams({ ...params, max_workers: value })}
                min={1}
                max={4}
                step={1}
                marks
                disabled={oneAtATime}
              />
              {oneAtATime && (
                <Typography variant="caption" sx={{ color: "text.secondary", display: 'block' }}>
                  {oneAtATimeNote}
                </Typography>
              )}
            </Box>
            <Box>
              <SettingChip
                label={t('imagesBatch.advanced.thumbnails')}
                on={params.generate_thumbnails}
                onToggle={(on) => setParams({ ...params, generate_thumbnails: on })}
              />
            </Box>
          </Stack>
        </Collapse>
      </Box>
    </Box>
  );
}

export default memo(ImageSettingsCard);
