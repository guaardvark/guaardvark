// The Infographic Prompt card: what to draw and the words to letter. Guided
// fields or one freeform prompt; the scene (or the freeform prompt) takes the
// card's free height. The line under it says what will be lettered and opens
// the prompt as the model receives it.

import React, { memo } from 'react';
import {
  Alert,
  Box,
  Button,
  IconButton,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  Typography,
} from '@mui/material';
import { InfoOutlined, Preview as PreviewIcon } from '@mui/icons-material';
import { crowdedLabels, letteredElements, quotedTextCount } from './infographicForm';
import { useUiTranslation } from '../../../i18n';

// A multiline field that fills what the card has left.
const fillFieldSx = {
  flex: 1,
  minHeight: 56,
  '& .MuiInputBase-root': { height: '100%', alignItems: 'flex-start' },
  // The visible textarea, not the hidden one MUI measures rows with.
  '& textarea:not([aria-hidden])': { height: '100% !important', overflowY: 'auto !important' },
};

const smallTextButtonSx = { textTransform: 'none', fontSize: '0.75rem', minWidth: 0, px: 1, py: 0.25 };
const shrink = { inputLabel: { shrink: true } };

function InfographicPromptCard({
  callouts,
  error,
  footer,
  hashtags,
  mode,
  model,
  models,
  onGenerate,
  onPreview,
  rawPrompt,
  scene,
  setCallouts,
  setError,
  setFooter,
  setHashtags,
  setMode,
  setModel,
  setRawPrompt,
  setScene,
  setTitle,
  title,
}) {
  const { t } = useUiTranslation();
  const structured = mode !== 'freeform';

  const lettered = letteredElements({ title, callouts, footer, hashtags });
  const parts = [
    lettered.title && t('images.infographic.lettered.title'),
    lettered.labels > 0 && t('images.infographic.lettered.labels', { count: lettered.labels }),
    lettered.footer && t('images.infographic.lettered.footer'),
    lettered.hashtags > 0 && t('images.infographic.lettered.hashtags', { count: lettered.hashtags }),
  ].filter(Boolean);
  const quoted = quotedTextCount(rawPrompt);
  const summary = structured
    ? (parts.length
      ? t('images.infographic.lettered.summary', { parts: parts.join(' · ') })
      : scene.trim() ? t('images.infographic.lettered.none') : t('images.infographic.blocked.noScene'))
    : (quoted
      ? t('images.infographic.quoted', { count: quoted })
      : t('images.infographic.quotedNone'));
  const crowded = structured ? crowdedLabels(models, model, lettered.labels) : null;

  // Ctrl+Enter (or Cmd+Enter) from any field queues it.
  const onKeyDown = (e) => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      onGenerate();
    }
  };

  return (
    <Box
      onKeyDown={onKeyDown}
      sx={{ p: 1.5, display: 'flex', flexDirection: 'column', gap: 1.25, height: '100%', boxSizing: 'border-box' }}
    >
      {/* The mode, and beside it the title when the card has the width. */}
      <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 1 }}>
        <ToggleButtonGroup
          value={structured ? 'structured' : 'freeform'}
          exclusive
          onChange={(_e, v) => v && setMode(v)}
          size="small"
          sx={{ '& .MuiToggleButton-root': { py: 0.25, px: 1.25, textTransform: 'none' } }}
        >
          <ToggleButton value="structured">{t('images.infographic.structured')}</ToggleButton>
          <ToggleButton value="freeform">{t('images.infographic.freeform')}</ToggleButton>
        </ToggleButtonGroup>
        <Tooltip arrow title={t('images.infographic.intro')}>
          <InfoOutlined tabIndex={0} sx={{ fontSize: 16, color: 'text.secondary' }} />
        </Tooltip>
        {structured && (
          <TextField
            label={t('images.infographic.titleLabel')}
            placeholder={t('images.infographic.titlePlaceholder')}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            size="small"
            sx={{ flex: '1 1 260px' }}
            slotProps={{ ...shrink, htmlInput: { maxLength: 90 } }}
          />
        )}
      </Box>

      {error && (
        <Alert severity="error" sx={{ py: 0 }} onClose={() => setError('')}>{error}</Alert>
      )}

      {structured ? (
        <>
          <TextField
            label={t('images.infographic.sceneLabel')}
            placeholder={t('images.infographic.scenePlaceholder')}
            value={scene}
            onChange={(e) => setScene(e.target.value)}
            multiline
            minRows={2}
            size="small"
            fullWidth
            slotProps={shrink}
            sx={fillFieldSx}
          />
          <TextField
            label={t('images.infographic.calloutsLabel')}
            placeholder={t('images.infographic.calloutsPlaceholder')}
            value={callouts}
            onChange={(e) => setCallouts(e.target.value)}
            multiline
            minRows={2}
            maxRows={6}
            size="small"
            fullWidth
            slotProps={shrink}
          />
          {/* Footer and hashtags share a line when the card is wide enough. */}
          <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 1.25 }}>
            <TextField
              label={t('images.infographic.footerLabel')}
              placeholder={t('images.infographic.footerPlaceholder')}
              value={footer}
              onChange={(e) => setFooter(e.target.value)}
              size="small"
              sx={{ flex: '3 1 240px' }}
              slotProps={{ ...shrink, htmlInput: { maxLength: 140 } }}
            />
            <TextField
              label={t('images.infographic.hashtagsLabel')}
              placeholder={t('images.infographic.hashtagsPlaceholder')}
              value={hashtags}
              onChange={(e) => setHashtags(e.target.value)}
              size="small"
              sx={{ flex: '2 1 180px' }}
              slotProps={shrink}
            />
          </Box>
        </>
      ) : (
        <TextField
          label={t('images.infographic.freeformLabel')}
          placeholder={t('images.infographic.freeformPlaceholder')}
          value={rawPrompt}
          onChange={(e) => setRawPrompt(e.target.value)}
          multiline
          minRows={4}
          size="small"
          fullWidth
          slotProps={shrink}
          sx={fillFieldSx}
        />
      )}

      {/* What will be lettered, and the prompt it becomes. */}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mt: -0.5, minHeight: 28 }}>
        <Typography variant="caption" noWrap title={summary} sx={{ color: 'text.secondary', flex: 1, minWidth: 0 }}>
          {summary}
        </Typography>
        {structured && (
          <Tooltip arrow title={t('images.infographic.preview.open')}>
            <span>
              <IconButton
                size="small"
                onClick={onPreview}
                disabled={!scene.trim()}
                aria-label={t('images.infographic.preview.open')}
              >
                <PreviewIcon fontSize="small" />
              </IconButton>
            </span>
          </Tooltip>
        )}
      </Box>

      {/* More labels than the chosen model keeps apart: say so, offer one that does. */}
      {crowded && (
        <Alert
          severity="warning"
          sx={{ py: 0, alignItems: 'center' }}
          action={crowded.alternative && (
            <Button color="inherit" size="small" onClick={() => setModel(crowded.alternative.id)} sx={smallTextButtonSx}>
              {t('images.infographic.crowdedSwitch', { model: crowded.alternative.name })}
            </Button>
          )}
        >
          {t('images.infographic.crowded', { model: crowded.model.name, limit: crowded.limit })}
        </Alert>
      )}
    </Box>
  );
}

export default memo(InfographicPromptCard);
