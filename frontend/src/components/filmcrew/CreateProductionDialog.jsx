import React, { useState, useEffect, useMemo } from 'react';
import {
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  Button,
  TextField,
  Autocomplete,
  Box,
  Alert,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  Chip,
  Typography
} from '@mui/material';
import { getProjects } from '../../api/projectService';
import ScheduleRequestButton from '../jobs/ScheduleRequestButton';
import { useUiTranslation } from '../../i18n';
import VideoLoraPanel, { loraChoicePayload, offeredFor } from '../videogen/VideoLoraPanel';
import LipSyncSwitch, { TALKING_MODEL_ID, lipSyncBlock } from './LipSyncSwitch';
import { LoadTemplateButton } from '../common/ProjectTemplateButtons';
import ImageLoraPanel, { imageLoraPayload, useImageLoraRows, useKeyframeLoraFamilies } from '../images/ImageLoraPanel';
import {
  SCRIPT_TEMPLATES,
  getTemplate,
  renderTemplate,
  suggestedName,
  unfilledPlaceholders,
} from './scriptTemplates';

const API_BASE = '/api';

const CreateProductionDialog = ({ open, onClose, onCreated, initialDraft }) => {
  const { t } = useUiTranslation();
  const [name, setName] = useState(initialDraft?.title || '');
  const [scriptText, setScriptText] = useState(initialDraft?.text || '');
  const [projectId, setProjectId] = useState(null);
  const [projects, setProjects] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  // Installed video models that can animate a storyboard still, from the
  // registry; a model that renders its own soundtrack is flagged so the
  // choice says what it changes (scene windows with spoken lines).
  const [videoModels, setVideoModels] = useState([]);
  const [videoModel, setVideoModel] = useState('');
  // Every model row, for the LoRA panel, and the model the backend picks
  // when the dialog names none.
  const [modelRows, setModelRows] = useState([]);
  const [activeI2v, setActiveI2v] = useState('');
  const [loras, setLoras] = useState({ adapters: [], text_encoder: '' });
  const [lipSync, setLipSync] = useState(false);
  // Image LoRAs for the storyboard stills. A production is not cast yet, so
  // any family a still may render on is offered; each LoRA rides on the
  // stills of its own family.
  const [imageLoras, setImageLoras] = useState([]);
  const imageLoraRows = useImageLoraRows(open);
  const stillFamilies = useKeyframeLoraFamilies({ library: true, enabled: open });
  // Frame shape for the storyboard stills and clips; empty sends nothing, so the backend default (16:9) applies.
  const [aspectRatio, setAspectRatio] = useState('');
  // A starting script (scriptTemplates.js). While the script is the template's
  // own text the fields write into it; a hand edit hands the script over.
  const [templateId, setTemplateId] = useState('');
  const [templateValues, setTemplateValues] = useState({});
  const [scriptEdited, setScriptEdited] = useState(false);
  const [nameEdited, setNameEdited] = useState(false);

  const template = getTemplate(templateId);
  const unfilled = template ? unfilledPlaceholders(t, templateId, scriptText) : [];

  const chooseTemplate = (id) => {
    // "Blank script" with no template chosen must not wipe a script typed by hand.
    if (id === templateId && !scriptEdited) return;
    if (!id && !templateId) return;
    setTemplateId(id);
    setTemplateValues({});
    setScriptEdited(false);
    setScriptText(id ? renderTemplate(t, id, {}) : '');
  };

  const setTemplateValue = (field, value) => {
    const next = { ...templateValues, [field]: value };
    setTemplateValues(next);
    setScriptText(renderTemplate(t, templateId, next));
    if (!nameEdited) setName(suggestedName(t, templateId, next));
  };

  // A template file fills the dialog; the fields stay editable and Create sends what they hold.
  const [loadedFile, setLoadedFile] = useState(null);
  const applyFile = (file) => {
    setLoadedFile(file);
    if (!file) return;
    resetTemplate();
    setName(file.name || '');
    setNameEdited(true);
    setScriptText(file.script_text || '');
    setAspectRatio(['9:16', '1:1'].includes(file.frame) ? file.frame : '');
    setVideoModel(videoModels.some((m) => m.id === file.video_model && m.is_ready) ? file.video_model : '');
  };

  const resetTemplate = () => {
    setTemplateId('');
    setTemplateValues({});
    setScriptEdited(false);
    setNameEdited(false);
  };

  useEffect(() => {
    if (open) {
      loadProjects();
      loadVideoModels();
    }
  }, [open]);

  const loadVideoModels = async () => {
    try {
      const res = await fetch(`${API_BASE}/batch-video/models`);
      const data = res.ok ? await res.json() : null;
      const rows = (data?.data?.models || []).filter(
        (m) => m.capabilities && (m.capabilities.supports_i2v || (m.capabilities.modes || []).includes('ref2v'))
      );
      setVideoModels(rows);
      setModelRows(data?.data?.models || []);
      setActiveI2v(data?.data?.active_i2v || '');
    } catch (e) {
      setVideoModels([]);
      setModelRows([]);
    }
  };

  const loadProjects = async () => {
    const data = await getProjects();
    if (Array.isArray(data)) {
      setProjects(data);
    }
  };

  // The model the clips render with: the chosen one, else the one the backend resolves.
  const clipModels = useMemo(() => [videoModel || activeI2v].filter(Boolean), [videoModel, activeI2v]);

  // Lip sync is sent only while its model is installed and fits this production.
  const lipSyncUsable = lipSync
    && Boolean(modelRows.find((m) => m.id === TALKING_MODEL_ID)?.is_ready)
    && !lipSyncBlock(t, modelRows, clipModels[0], aspectRatio);

  // What Create sends now and a scheduled production sends later.
  const productionPayload = () => {
    const settings = {
      ...(videoModel ? { video_model: videoModel } : {}),
      ...(aspectRatio ? { aspect_ratio: aspectRatio } : {}),
      ...loraChoicePayload(loras, offeredFor(modelRows, clipModels)),
      ...(lipSyncUsable ? { lip_sync: true } : {}),
    };
    const stillLoras = imageLoraPayload(imageLoras, imageLoraRows, stillFamilies.families);
    if (stillLoras.length) settings.image_loras = stillLoras;
    return {
      name,
      script_text: scriptText,
      project_id: projectId?.id || null,
      ...(Object.keys(settings).length ? { settings } : {})
    };
  };

  const handleSubmit = async () => {
    if (!name || !scriptText) {
      setError(t('filmCrew.create.required'));
      return;
    }

    setLoading(true);
    setError(null);
    try {
      const payload = productionPayload();
      await onCreated(payload);
      onClose();
      // Reset form
      setName('');
      setScriptText('');
      setProjectId(null);
      setVideoModel('');
      setAspectRatio('');
      setLoras({ adapters: [], text_encoder: '' });
      setLipSync(false);
      setImageLoras([]);
      resetTemplate();
      setLoadedFile(null);
    } catch (err) {
      setError(err.response?.data?.error || err.message || t('filmCrew.create.failed'));
    } finally {
      setLoading(false);
    }
  };

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth>
      <DialogTitle>{t('filmCrew.create.title')}</DialogTitle>
      <DialogContent>
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2, mt: 1 }}>
          {error && <Alert severity="error">{error}</Alert>}
          <LoadTemplateButton kind="film" loaded={loadedFile} onLoaded={applyFile} disabled={loading} />
          {loadedFile && (
            <Typography variant="caption" sx={{ color: 'text.secondary', mt: -1 }}>
              {t('projectTemplates.filmCrewLoaded', { name: loadedFile.name })}
            </Typography>
          )}
          <TextField
            label={t('filmCrew.create.name')}
            fullWidth
            value={name}
            onChange={(e) => {
              setName(e.target.value);
              setNameEdited(true);
            }}
            required
          />
          <Autocomplete
            options={projects}
            getOptionLabel={(option) => option.name || ''}
            renderInput={(params) => <TextField {...params} label={t('filmCrew.create.project')} />}
            value={projectId}
            onChange={(_, newValue) => setProjectId(newValue)}
          />
          {videoModels.length > 0 && (
            <FormControl fullWidth size="small">
              <InputLabel>{t('filmCrew.create.videoModel')}</InputLabel>
              <Select
                value={videoModel}
                onChange={(e) => setVideoModel(e.target.value)}
                label={t('filmCrew.create.videoModel')}
              >
                <MenuItem value="">{t('filmCrew.create.defaultVideoModel')}</MenuItem>
                {videoModels.map((m) => (
                  <MenuItem key={m.id} value={m.id} disabled={!m.is_ready}>
                    <Box>
                      <Typography variant="body2">
                        {m.name}{m.is_ready ? '' : ` ${t('filmCrew.create.notInstalled')}`}
                      </Typography>
                      <Typography variant="caption" sx={{ color: "text.secondary" }}>
                        {m.capabilities.audio_out
                          ? t('filmCrew.create.audioModelHint')
                          : t('filmCrew.create.silentModelHint')}
                        {m.license?.attribution ? ` · ${m.license.attribution}` : ''}
                      </Typography>
                    </Box>
                  </MenuItem>
                ))}
              </Select>
            </FormControl>
          )}
          {clipModels.length > 0 && (
            <VideoLoraPanel
              models={clipModels}
              rows={modelRows}
              value={loras}
              onChange={setLoras}
              title={t('videoGenerator.loras.title')}
            />
          )}
          <FormControl fullWidth size="small">
            <InputLabel>{t('filmCrew.create.frame')}</InputLabel>
            <Select
              value={aspectRatio}
              onChange={(e) => setAspectRatio(e.target.value)}
              label={t('filmCrew.create.frame')}
            >
              <MenuItem value="">{t('filmCrew.create.frameWide')}</MenuItem>
              <MenuItem value="9:16">{t('filmCrew.create.frameTall')}</MenuItem>
              <MenuItem value="1:1">{t('filmCrew.create.frameSquare')}</MenuItem>
            </Select>
          </FormControl>
          <ImageLoraPanel
            families={stillFamilies.families}
            reason={stillFamilies.reason}
            rows={imageLoraRows}
            value={imageLoras}
            onChange={setImageLoras}
            title={t('imagesBatch.keyframeLoras.title')}
          />
          <LipSyncSwitch
            on={lipSync}
            onChange={setLipSync}
            rows={modelRows}
            onInstalled={loadVideoModels}
            videoModel={clipModels[0]}
            aspectRatio={aspectRatio}
          />
          <Box>
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
              <Typography variant="body2" sx={{ color: 'text.secondary' }}>
                {t('filmCrew.templates.startFrom')}
              </Typography>
              <Chip
                label={t('filmCrew.templates.blank')}
                size="small"
                color={templateId ? 'default' : 'primary'}
                variant={templateId ? 'outlined' : 'filled'}
                onClick={() => chooseTemplate('')}
              />
              {SCRIPT_TEMPLATES.map((tpl) => (
                <Chip
                  key={tpl.id}
                  label={t(`filmCrew.templates.${tpl.id}.label`)}
                  size="small"
                  color={templateId === tpl.id ? 'primary' : 'default'}
                  variant={templateId === tpl.id ? 'filled' : 'outlined'}
                  onClick={() => chooseTemplate(tpl.id)}
                  data-testid={`script-template-${tpl.id}`}
                />
              ))}
            </Box>
            {template && (
              <>
                <Typography variant="caption" sx={{ display: 'block', color: 'text.secondary', mt: 0.75 }}>
                  {t(`filmCrew.templates.${templateId}.help`)}
                </Typography>
                {scriptEdited ? (
                  <Typography variant="caption" sx={{ display: 'block', color: 'text.secondary', mt: 0.75 }}>
                    {t('filmCrew.templates.editedHint')}
                  </Typography>
                ) : (
                  <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' }, gap: 1.5, mt: 1.5 }}>
                    {template.fields.map((field) => (
                      <TextField
                        key={field}
                        size="small"
                        label={t(`filmCrew.templates.${templateId}.fields.${field}`)}
                        value={templateValues[field] || ''}
                        onChange={(e) => setTemplateValue(field, e.target.value)}
                      />
                    ))}
                  </Box>
                )}
              </>
            )}
          </Box>
          <TextField
            label={t('filmCrew.create.script')}
            fullWidth
            multiline
            rows={10}
            value={scriptText}
            onChange={(e) => {
              setScriptText(e.target.value);
              if (templateId) setScriptEdited(true);
            }}
            required
            placeholder={t('filmCrew.create.scriptPlaceholder')}
            // The markup tokens go in as values: they are syntax the screenwriter
            // parses, and a literal {{…}} in the string would be read as a placeholder.
            helperText={t('filmCrew.create.castingMarkup', {
              pin: '[[Name]]',
              pinKind: '[[Name:prop]]',
              inline: '{{Name:prop}}',
            })}
          />
          {unfilled.length > 0 && (
            <Alert severity="info" data-testid="script-template-unfilled">
              {t('filmCrew.templates.unfilled', { placeholders: unfilled.join(', ') })}
            </Alert>
          )}
        </Box>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={loading}>{t('filmCrew.create.cancel')}</Button>
        <ScheduleRequestButton
          disabled={loading || !name || !scriptText || unfilled.length > 0}
          tooltip={t('filmCrew.schedule.startHelp')}
          onScheduled={onClose}
          job={() => ({
            type: 'film_crew',
            variant: 'start',
            name: t('filmCrew.schedule.startName', { name }),
            request: productionPayload(),
          })}
        />
        <Button 
          onClick={handleSubmit} 
          variant="contained" 
          disabled={loading || !name || !scriptText || unfilled.length > 0}
        >
          {loading ? t('filmCrew.create.creating') : t('filmCrew.create.submit')}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

export default CreateProductionDialog;
