import React from 'react';
import { 
  List, 
  ListItem, 
  ListItemText, 
  ListItemButton, 
  Typography, 
  Paper, 
  Chip,
  Box
} from '@mui/material';
import { useUiTranslation, translate, uiLocale } from '../../i18n';

const getStatusColor = (status, stage) => {
  if (status === 'complete' || stage === 'complete') return 'success';
  if (status?.startsWith('failed')) return 'error';
  if (status?.startsWith('cancelled')) return 'default';
  if (['casting', 'awaiting_approval'].includes(stage) || ['casting', 'awaiting_approval'].includes(status)) {
    return 'warning';
  }
  return 'info';
};

const sentenceCase = (text) => text.charAt(0).toUpperCase() + text.slice(1);

const chipLabel = (p) => {
  if (p.status?.startsWith('failed')) {
    return sentenceCase(translate('filmCrew.list.failedAt', { stage: (p.current_stage || '').replace(/_/g, ' ') }));
  }
  if (p.status?.startsWith('cancelled')) {
    return sentenceCase(translate('filmCrew.list.cancelledAt', { stage: (p.current_stage || '').replace(/_/g, ' ') }));
  }
  if (p.gpu_wait) return translate('filmCrew.list.waitingForGpu');
  return sentenceCase((p.current_stage || p.status || '').replace(/_/g, ' '));
};

const ProductionList = ({ productions, selectedId, onSelect }) => {
  const { t } = useUiTranslation();
  return (
    <Paper sx={{ height: '100%', overflowY: 'auto', borderRight: 1, borderColor: 'divider' }}>
      <List>
        {productions.map((p) => (
          <ListItem key={p.id} disablePadding>
            <ListItemButton 
              selected={selectedId === p.id}
              onClick={() => onSelect(p.id)}
            >
              <ListItemText
                primary={p.name}
                secondary={
                  <Box component="div" sx={{ display: 'flex', alignItems: 'center', mt: 0.5 }}>
                    <Chip
                      label={chipLabel(p)}
                      size="small"
                      color={getStatusColor(p.status, p.current_stage)}
                      sx={{ height: 20, fontSize: '0.65rem' }}
                    />
                    <Typography component="span" variant="caption" sx={{ ml: 1 }}>
                      {new Date(p.created_at).toLocaleDateString(uiLocale())}
                    </Typography>
                  </Box>
                }
                slotProps={{
                  secondary: { component: 'div' }
                }}
              />
            </ListItemButton>
          </ListItem>
        ))}
        {productions.length === 0 && (
          <Box sx={{ p: 3, textAlign: 'center' }}>
            <Typography variant="body2" sx={{ color: "text.secondary" }}>
              {t('filmCrew.list.empty')}
            </Typography>
          </Box>
        )}
      </List>
    </Paper>
  );
};

export default ProductionList;
