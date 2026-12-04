// The Image Gen Prompt card: what to make. Single, bulk, CSV or blueprint
// input, the cast, the prompt itself (which takes whatever height the card
// has), the look and the negative prompt. Help text sits in tooltips so the
// prompt box gets the room.

import React, { memo } from "react";
import {
  Box,
  Typography,
  Button,
  TextField,
  Alert,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  IconButton,
} from '@mui/material';
import {
  Upload,
  PlayArrow,
  GetApp,
  Cancel,
  InfoOutlined,
  ListAlt as PreviewIcon,
} from '@mui/icons-material';
import CharacterPicker from '../../filmcrew/CharacterPicker';
import { POLLABLE_STATUSES } from '../../../hooks/useImageBatchQueue';
import DeferredPromptField from '../DeferredPromptField';
import PromptTokenCounter from '../PromptTokenCounter';
import GpuGateBanner from '../../common/GpuGateBanner';
import PromptWandButton from '../../common/PromptWandButton';
import { rewriteImagePrompts } from '../../../api/promptWandService';
import { Hint, SettingChip } from '../../settings/ui';
import { useUiTranslation } from '../../../i18n';

const CONTENT_TYPES = [
  ['auto', 'auto'],
  ['person_portrait', 'portrait'],
  ['person_full_body', 'fullBody'],
  ['person_working', 'working'],
  ['product_photo', 'product'],
  ['landscape', 'landscape'],
  ['infographic_preset', 'infographic'],
  ['general', 'general'],
];

const EXAMPLE_PROMPTS =
  'A majestic mountain landscape at sunset\n' +
  'A cat sitting on a windowsill\n' +
  'Abstract geometric patterns in blue\n' +
  'Portrait of a wise old wizard\n' +
  'A futuristic city skyline';

// The prompt box fills the card: the field, its outline and the textarea all
// stretch, and the textarea scrolls inside once the text is longer.
const fillFieldSx = {
  flex: 1,
  minHeight: 96,
  '& .MuiInputBase-root': {
    height: '100%',
    alignItems: 'flex-start',
    borderRadius: 1,
    fontFamily: 'monospace',
    fontSize: '0.88rem',
  },
  // The visible textarea, not the hidden one MUI measures rows with.
  '& textarea:not([aria-hidden])': { height: '100% !important', overflowY: 'auto !important' },
};

const smallTextButtonSx = { textTransform: 'none', fontSize: '0.75rem', minWidth: 0, px: 1, py: 0.25 };

function ImagePromptCard({
  activeBatch,
  batchItems,
  blockDetail,
  blockReason,
  blueprintFile,
  blueprintFileInputRef,
  cancelGeneration,
  castSubjectIds,
  csvFile,
  directorGuidance,
  downloadTemplate,
  enhanceAnatomy,
  fileInputRef,
  finalPrompts,
  gpuBusy,
  handleBlueprintFileUpload,
  handleDirectorExpand,
  handleFileUpload,
  handlePresetChange,
  inputMode,
  installBlocksStart,
  installButton,
  installName,
  installNeed,
  isExpanding,
  loading,
  lookAndFeel,
  negativePrompt,
  params,
  promptFlushRef,
  prosePrompts,
  queue,
  selectedPreset,
  setBatchItems,
  setCastSubjectIds,
  setEnhanceAnatomy,
  setInputMode,
  setLookAndFeel,
  setNegativePrompt,
  setShowPromptPreview,
  showStart,
  startGeneration,
  uniquePromptCount,
  unusedNegAnat,
}) {
  const { t } = useUiTranslation();
  const typed = inputMode === 'single' || inputMode === 'bulk';
  const modeHelp = {
    single: `${t('imagesBatch.single.help')} ${t('imagesBatch.single.note')}`,
    bulk: t('imagesBatch.bulk.tip'),
    csv: t('imagesBatch.csv.title'),
    blueprint: t('imagesBatch.blueprint.help'),
  }[inputMode];

  return (
    <Box sx={{ p: 1.5, display: 'flex', flexDirection: 'column', gap: 1.25, flex: 1, minHeight: 0 }}>
      {/* Input method: one compact row, its help on the info mark. */}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
        <ToggleButtonGroup
          size="small"
          exclusive
          fullWidth
          value={inputMode}
          onChange={(e, mode) => mode && setInputMode(mode)}
          aria-label={t('imagesBatch.input.title')}
          sx={{ '& .MuiToggleButton-root': { textTransform: 'none', py: 0.4, fontSize: '0.78rem', lineHeight: 1.2 } }}
        >
          <ToggleButton value="single">{t('imagesBatch.input.single')}</ToggleButton>
          <ToggleButton value="bulk">{t('imagesBatch.input.bulk')}</ToggleButton>
          <ToggleButton value="csv">{t('imagesBatch.input.csv')}</ToggleButton>
          <ToggleButton value="blueprint">{t('imagesBatch.input.blueprint')}</ToggleButton>
        </ToggleButtonGroup>
        <Tooltip title={modeHelp} arrow>
          <InfoOutlined fontSize="small" sx={{ color: 'text.secondary', flexShrink: 0 }} />
        </Tooltip>
      </Box>

      {/* Cast: a row of small portraits; nothing when no character is trained. */}
      {typed && (
        <CharacterPicker
          value={castSubjectIds}
          onChange={setCastSubjectIds}
          onlyTrained
          compact
          label={t('imagesBatch.cast.title')}
          help={t('imagesBatch.cast.help')}
        />
      )}

      {/* Content type: only tag-style models take it. */}
      {typed && !prosePrompts && (
        <FormControl fullWidth size="small">
          <InputLabel>{t('imagesBatch.contentType.title')}</InputLabel>
          <Select
            value={selectedPreset}
            label={t('imagesBatch.contentType.title')}
            onChange={(e) => handlePresetChange(e.target.value)}
            renderValue={(v) => {
              const match = CONTENT_TYPES.find(([value]) => value === v);
              return match ? t(`imagesBatch.contentType.${match[1]}`) : v;
            }}
          >
            {CONTENT_TYPES.map(([value, key]) => (
              <MenuItem key={value} value={value}>
                <Box>
                  <Typography variant="body2" sx={{ fontWeight: 500 }}>{t(`imagesBatch.contentType.${key}`)}</Typography>
                  <Typography variant="caption" sx={{ color: "text.secondary" }}>
                    {t(`imagesBatch.contentType.${key}Help`)}
                  </Typography>
                </Box>
              </MenuItem>
            ))}
          </Select>
        </FormControl>
      )}

      {typed && (
        <>
          <DeferredPromptField
            fullWidth
            multiline
            minRows={3}
            label={inputMode === 'single' ? t('imagesBatch.input.single') : t('imagesBatch.bulk.title')}
            placeholder={inputMode === 'single' ? t('imagesBatch.single.placeholder') : t('imagesBatch.bulk.placeholder')}
            value={batchItems}
            onCommit={setBatchItems}
            flushRef={promptFlushRef}
            variant="outlined"
            slotProps={{ inputLabel: { shrink: true } }}
            sx={fillFieldSx}
          />
          {/* One line under the prompt: its length, the count, and the prompt tools. */}
          <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', columnGap: 1, rowGap: 0.25, mt: -0.5 }}>
            <PromptTokenCounter prompts={finalPrompts} model={params.model} />
            {inputMode === 'bulk' && (
              <Typography variant="caption" sx={{ color: "text.secondary" }}>
                {t('imagesBatch.bulk.ready', { count: uniquePromptCount })}
              </Typography>
            )}
            <Box sx={{ flex: 1 }} />
            {inputMode === 'bulk' && (
              <Button
                variant="text"
                size="small"
                onClick={() => {
                  setBatchItems(EXAMPLE_PROMPTS);
                  setLookAndFeel('photorealistic, professional photography, sharp focus, natural lighting');
                }}
                sx={smallTextButtonSx}
              >
                {t('imagesBatch.bulk.loadExamples')}
              </Button>
            )}
            {/* /batch-image/expand-concept: the chat model turns the idea into
                one prompt per shot and fills the prompt box with them. */}
            <Tooltip arrow title={t('imagesBatch.director.expandTooltip')}>
              <span>
                <Button
                  variant="text"
                  size="small"
                  onClick={handleDirectorExpand}
                  disabled={isExpanding || !(batchItems || lookAndFeel).trim()}
                  sx={smallTextButtonSx}
                >
                  {isExpanding ? t('imagesBatch.director.expanding') : t('imagesBatch.director.expand')}
                </Button>
              </span>
            </Tooltip>
            {/* /batch-image/rewrite-prompt: the chat-model rewrite this model's
                render would make, written into the box to read, edit or undo. */}
            <PromptWandButton
              value={batchItems}
              getValue={() => (promptFlushRef.current ? promptFlushRef.current() : batchItems)}
              onChange={setBatchItems}
              perLine={inputMode === 'bulk'}
              rewrite={(prompts) => rewriteImagePrompts(prompts, {
                model: params.model,
                style: params.style,
                guidance: directorGuidance,
              })}
            />
            <Tooltip arrow title={t('imagesBatch.look.preview')}>
              <IconButton size="small" onClick={() => setShowPromptPreview(true)} aria-label={t('imagesBatch.look.preview')}>
                <PreviewIcon fontSize="small" />
              </IconButton>
            </Tooltip>
          </Box>

          <TextField
            fullWidth
            multiline
            minRows={1}
            maxRows={4}
            size="small"
            label={t('imagesBatch.look.title')}
            // The placeholder's first line only: a field sizes itself to its placeholder.
            placeholder={t('imagesBatch.look.placeholder').split('\n')[0]}
            value={lookAndFeel}
            onChange={(e) => setLookAndFeel(e.target.value)}
            slotProps={{ inputLabel: { shrink: true } }}
          />
          {/* Shown only for models that read a negative prompt. */}
          {!unusedNegAnat && (
            <TextField
              fullWidth
              multiline
              minRows={1}
              maxRows={3}
              size="small"
              label={t('imagesBatch.negative.label')}
              placeholder="blurry, distorted hands, extra fingers"
              value={negativePrompt}
              onChange={(e) => setNegativePrompt(e.target.value)}
              slotProps={{ inputLabel: { shrink: true } }}
            />
          )}
          {/* The backend adds the anatomy phrasing only on the tag path
              (offline_image_generator.enhance_prompt_for_quality), so the
              switch appears only for tag-style models. */}
          {!prosePrompts && (
            <Box>
              <SettingChip
                label={t('imagesBatch.anatomy.label')}
                on={enhanceAnatomy}
                tooltip={t('imagesBatch.anatomy.tooltip')}
                onToggle={setEnhanceAnatomy}
              />
            </Box>
          )}
        </>
      )}

      {inputMode === 'csv' && (
        <Box>
          <input
            type="file"
            accept=".csv"
            onChange={handleFileUpload}
            ref={fileInputRef}
            style={{ display: 'none' }}
          />
          <Button
            startIcon={<Upload />}
            onClick={() => fileInputRef.current?.click()}
            variant="outlined"
            fullWidth
            sx={{ mb: 1, textTransform: 'none', borderRadius: 1, py: 1 }}
          >
            {t('imagesBatch.csv.upload')}
          </Button>
          {csvFile && (
            <Alert severity="info" sx={{ mb: 1, borderRadius: 1 }}>
              {t('imagesBatch.csv.selected', { name: csvFile.name })}
            </Alert>
          )}
          <Button startIcon={<GetApp />} onClick={downloadTemplate} variant="text" size="small" sx={{ textTransform: 'none' }}>
            {t('imagesBatch.csv.template')}
          </Button>
        </Box>
      )}

      {inputMode === 'blueprint' && (
        <Box>
          <input
            type="file"
            accept=".csv"
            onChange={handleBlueprintFileUpload}
            ref={blueprintFileInputRef}
            style={{ display: 'none' }}
          />
          <Button
            startIcon={<Upload />}
            onClick={() => blueprintFileInputRef.current?.click()}
            variant="outlined"
            fullWidth
            sx={{ mb: 1, textTransform: 'none', borderRadius: 1, py: 1 }}
          >
            {t('imagesBatch.blueprint.upload')}
          </Button>
          {blueprintFile && (
            <Alert severity="info" sx={{ mb: 1, borderRadius: 1 }}>
              {t('imagesBatch.csv.selected', { name: blueprintFile.name })}
            </Alert>
          )}
          <Typography variant="caption" sx={{ color: "text.secondary" }}>
            {t('imagesBatch.blueprint.format')}
          </Typography>
        </Box>
      )}

      {/* What stops a start, said where the prompt is. */}
      <GpuGateBanner gpuBusy={gpuBusy} blockReason={blockReason} blockDetail={blockDetail} queueMode />
      {installNeed && (
        <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 1 }}>
          <Hint>
            {installNeed.blocks
              ? t('imagesBatch.install.startOff', { model: installName })
              : t('imagesBatch.install.noModelShort')}
          </Hint>
          {installButton}
        </Box>
      )}

      {/* Start lives in the page header; a page shown without one gets it here. */}
      {showStart && (
        <Box sx={{ display: 'flex', gap: 1 }}>
          <Button
            variant="contained"
            onClick={startGeneration}
            disabled={loading || installBlocksStart}
            startIcon={<PlayArrow />}
            fullWidth
            sx={{ textTransform: 'none', borderRadius: 1, fontWeight: 600 }}
          >
            {loading
              ? t('imagesBatch.actions.queuing')
              : (queue.some((q) => POLLABLE_STATUSES.has(q.status))
                ? t('imagesBatch.actions.addToQueue')
                : t('imagesBatch.actions.start'))}
          </Button>
          {activeBatch && POLLABLE_STATUSES.has(activeBatch.status) && (
            <Button
              variant="outlined"
              onClick={cancelGeneration}
              startIcon={<Cancel />}
              color="error"
              sx={{ textTransform: 'none', borderRadius: 1, fontWeight: 600 }}
            >
              {t('imagesBatch.actions.cancel')}
            </Button>
          )}
        </Box>
      )}
    </Box>
  );
}

export default memo(ImagePromptCard);
