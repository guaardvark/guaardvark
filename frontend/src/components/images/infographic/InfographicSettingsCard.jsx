// The Infographic Settings card: model, style, shape, count and seed. Each
// shape is drawn in its own proportions and names the size the chosen model
// renders it at.

import React, { memo } from 'react';
import {
  Box,
  Button,
  ButtonBase,
  IconButton,
  MenuItem,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import { alpha } from '@mui/material/styles';
import { InfoOutlined, Tune as ManageModelsIcon } from '@mui/icons-material';
import { ChoiceChips } from '../../settings/ui';
import { INFOGRAPHIC_ASPECTS, INFOGRAPHIC_STYLES } from '../../../api/infographicService';
import { IMAGE_MAX_SEED, clampQuantity, parseImageSeed } from '../../../utils/batchImageSettings';
import { useUiTranslation } from '../../../i18n';

const rowSx = { display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' };
const rowLabelSx = { color: 'text.secondary', lineHeight: 1.6, width: 52, flexShrink: 0 };

// The longest side of a shape tile's drawing, in px.
const TILE_SIDE = 20;

/** One aspect as a button: the shape drawn to proportion over its ratio. */
const ShapeTile = ({ aspect, on, onPick, tooltip }) => {
  const w = aspect.ratio >= 1 ? TILE_SIDE : Math.round(TILE_SIDE * aspect.ratio);
  const h = aspect.ratio >= 1 ? Math.round(TILE_SIDE / aspect.ratio) : TILE_SIDE;
  return (
    <Tooltip arrow title={tooltip}>
      <ButtonBase
        role="radio"
        aria-checked={on}
        aria-label={aspect.name}
        onClick={() => !on && onPick(aspect.value)}
        sx={(theme) => ({
          width: 44,
          height: 40,
          borderRadius: 1,
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'flex-end',
          gap: 0.25,
          pb: 0.25,
          border: '1px solid',
          borderColor: on ? alpha(theme.palette.primary.main, 0.55) : alpha(theme.palette.text.primary, 0.18),
          bgcolor: on ? alpha(theme.palette.primary.main, 0.18) : 'transparent',
          color: on ? 'text.primary' : 'text.secondary',
          fontSize: '0.68rem',
          '&:hover': { bgcolor: on ? alpha(theme.palette.primary.main, 0.26) : alpha(theme.palette.text.primary, 0.06) },
          '&.Mui-focusVisible': { outline: `2px solid ${alpha(theme.palette.primary.main, 0.6)}`, outlineOffset: 1 },
        })}
      >
        <Box sx={{ flex: 1, display: 'flex', alignItems: 'center' }}>
          <Box sx={{ width: w, height: h, borderRadius: '2px', border: '1.5px solid', borderColor: 'currentColor' }} />
        </Box>
        {aspect.value}
      </ButtonBase>
    </Tooltip>
  );
};

function InfographicSettingsCard({
  aspect,
  model,
  models,
  onManageModels,
  quantity,
  seedText,
  setAspect,
  setModel,
  setQuantity,
  setSeedText,
  setStyle,
  statusLoaded,
  style,
}) {
  const { t } = useUiTranslation();
  const installed = models.filter((m) => m.installed);
  const chosen = installed.find((m) => m.id === model);
  const chosenAspect = INFOGRAPHIC_ASPECTS.find((a) => a.value === aspect) || INFOGRAPHIC_ASPECTS[0];
  const size = chosen?.canvas?.[chosenAspect.value];
  const typedSeed = parseImageSeed(seedText);
  const seedTooLarge = typedSeed == null && Boolean(seedText.trim());
  const seedHelp = typedSeed == null
    ? t('images.infographic.seedBlank')
    : t('imagesBatch.seed.fixed', { seed: typedSeed });

  return (
    <Box sx={{ p: 1.25, display: 'flex', flexDirection: 'column', gap: 1 }}>
      {/* Model with the dialog that installs the others, then count and seed
          on the same line when the card has the width. */}
      <Box>
        <Box sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', columnGap: 0.5, rowGap: 1.25 }}>
         <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, flex: '3 1 250px', minWidth: 0 }}>
          <TextField
            select
            label={t('images.infographic.model')}
            value={chosen ? model : ''}
            onChange={(e) => setModel(e.target.value)}
            size="small"
            fullWidth
            disabled={!installed.length}
            slotProps={{ select: { renderValue: () => chosen?.name || '' } }}
          >
            {models.map((m) => (
              <MenuItem key={m.id} value={m.id} disabled={!m.installed}>
                <Box sx={{ minWidth: 0 }}>
                  <Typography variant="body2">
                    {m.name}
                    {!m.installed && (
                      <Typography component="span" variant="caption" sx={{ color: 'text.secondary', ml: 1 }}>
                        {t('images.infographic.notInstalled')}
                      </Typography>
                    )}
                  </Typography>
                  {m.license_note && (
                    <Typography variant="caption" sx={{ color: 'warning.main', display: 'block' }}>
                      {m.license_note}
                    </Typography>
                  )}
                </Box>
              </MenuItem>
            ))}
          </TextField>
          {chosen?.description && (
            <Tooltip arrow title={chosen.description}>
              <InfoOutlined tabIndex={0} sx={{ fontSize: 16, color: 'text.secondary' }} />
            </Tooltip>
          )}
          <Tooltip arrow title={t('images.infographic.manageModels')}>
            <IconButton size="small" onClick={onManageModels} aria-label={t('images.infographic.manageModels')}>
              <ManageModelsIcon fontSize="small" />
            </IconButton>
          </Tooltip>
         </Box>
          <TextField
            label={t('images.infographic.quantity')}
            type="number"
            value={quantity}
            onChange={(e) => setQuantity(clampQuantity(e.target.value))}
            size="small"
            sx={{ width: 84, ml: 0.5 }}
            slotProps={{ htmlInput: { min: 1, max: 100 } }}
          />
          <Tooltip arrow title={seedHelp}>
            <TextField
              size="small"
              label={t('imagesBatch.seed.label')}
              placeholder={t('imagesBatch.seed.placeholder')}
              value={seedText}
              onChange={(e) => setSeedText(e.target.value.replace(/\D/g, '').slice(0, String(IMAGE_MAX_SEED).length))}
              error={seedTooLarge}
              helperText={seedTooLarge ? t('imagesBatch.seed.tooLarge', { max: IMAGE_MAX_SEED }) : undefined}
              sx={{ flex: '1 1 130px', ml: 0.5 }}
              slotProps={{ htmlInput: { inputMode: 'numeric' } }}
            />
          </Tooltip>
        </Box>
        {chosen?.license_note && (
          <Typography variant="caption" noWrap title={chosen.license_note} sx={{ color: 'warning.main', display: 'block', mt: 0.5 }}>
            {chosen.license_note}
          </Typography>
        )}
        {/* Nothing can render without a model: say it here, with the way to get one. */}
        {statusLoaded && !installed.length && (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mt: 0.5 }}>
            <Typography variant="caption" sx={{ color: 'warning.main', flex: 1 }}>
              {t('images.infographic.noModelShort')}
            </Typography>
            <Button size="small" variant="outlined" onClick={onManageModels} sx={{ textTransform: 'none', py: 0 }}>
              {t('images.infographic.installModel')}
            </Button>
          </Box>
        )}
      </Box>

      <Box sx={rowSx}>
        <Typography variant="overline" sx={rowLabelSx}>{t('images.infographic.style')}</Typography>
        <ChoiceChips
          ariaLabel={t('images.infographic.style')}
          value={style}
          onChange={setStyle}
          options={INFOGRAPHIC_STYLES.map((s) => ({ value: s.value, label: s.short, tooltip: s.label }))}
        />
      </Box>

      <Box sx={rowSx}>
        <Typography variant="overline" sx={rowLabelSx}>{t('images.infographic.aspect')}</Typography>
        <Box role="radiogroup" aria-label={t('images.infographic.aspect')} sx={{ display: 'inline-flex', gap: 0.75, flexWrap: 'wrap' }}>
          {INFOGRAPHIC_ASPECTS.map((a) => (
            <ShapeTile
              key={a.value}
              aspect={a}
              on={a.value === chosenAspect.value}
              onPick={setAspect}
              tooltip={`${a.name}: ${a.use}`}
            />
          ))}
        </Box>
        <Typography variant="caption" sx={{ color: 'text.secondary' }}>
          {size
            ? t('images.infographic.shapeLine', { name: chosenAspect.name, width: size[0], height: size[1] })
            : chosenAspect.name}
        </Typography>
      </Box>

    </Box>
  );
}

export default memo(InfographicSettingsCard);
