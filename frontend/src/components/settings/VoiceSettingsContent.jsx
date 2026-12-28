import React, { useState } from "react";
import { Link as RouterLink } from "react-router-dom";
import {
  Link,
  Typography,
  Box,
  Button,
  CircularProgress,
  Grid,
  Chip,
  Tooltip,
} from "@mui/material";
import MuiAlert from "@mui/material/Alert";
import FileDownloadIcon from "@mui/icons-material/FileDownload";
import ContentCopyIcon from "@mui/icons-material/ContentCopy";
import VoiceListeningSettings from "../voice/VoiceListeningSettings";
import SpeechModelSelect from "../voice/SpeechModelSelect";
import SystemVoiceRow from "./SystemVoiceRow";
import SingInVoiceSetting from "./SingInVoiceSetting";
import { SettingChip } from "./ui";
import { useUiTranslation, Trans } from "../../i18n";
import { useDownloadStatus, useInstallThen } from "../../stores/useModelDownloadsStore";
import { startPlugin } from "../../api/pluginsService";
import {
  groupReplyVoices,
  isSavedVoiceId,
  savedVoiceClipName,
} from "../../config/voiceDefaults";

const VoiceSettingsContent = ({
  voiceSettings,
  availableVoices,
  voiceStatus,
  voiceError,
  isVoiceLoading,
  isVoiceTestPlaying,
  isInstallingVoice,
  isInstallingWhisper,
  voiceModelsStatus,
  handleVoiceSettingChange,
  installWhisperCpp,
  installWhisperSpeechModel,
  installDefaultVoiceModel,
  testVoice,
  systemName,
  whisperManualInstall,
  onCopyWhisperCommand,
  onManageVoiceModels,
  onReloadVoices,
  showMessage,
}) => {
  const { t } = useUiTranslation();
  const whisperCliMissing = voiceStatus && voiceStatus.whisper_installed === false;
  const pendingManual = whisperManualInstall
    || (whisperCliMissing && voiceStatus?.can_auto_install === false && voiceStatus?.manual_command
      ? {
        command: voiceStatus.manual_command,
        reason: t("settingsSections.voice.manualReason"),
      }
      : null);
  const installTooltip = voiceStatus?.install_method === 'pkexec'
    ? t("settingsSections.voice.installTooltipPkexec")
    : t("settingsSections.voice.installTooltip");

  // The person's own saved voices are listed first, in their own group.
  const { saved: myVoices, builtIn: builtInVoices } = groupReplyVoices(availableVoices);
  const chosenVoice = availableVoices.find((voice) => voice.id === voiceSettings.voice);
  // A saved voice that is chosen but no longer listed was deleted, or its
  // consent was withdrawn; it stays the choice until the person picks another.
  const ownVoiceGone = isSavedVoiceId(voiceSettings.voice) && !chosenVoice;
  const ownVoiceStopped = Boolean(chosenVoice) && isSavedVoiceId(chosenVoice.id) && chosenVoice.available === false;

  // A voice that is not on this machine is installed by pressing its chip,
  // then chosen; a saved voice whose plugin is stopped starts the plugin.
  const voiceDownload = useDownloadStatus("voice");
  const voiceInstall = useInstallThen({
    isReady: (item) => availableVoices.some((v) => v.id === item.key && v.available !== false),
    reload: onReloadVoices,
  });
  const [startingFor, setStartingFor] = useState(null);
  const installThenChoose = (voice) => {
    voiceInstall.start(
      { kind: "voice", key: voice.id, name: voice.name, body: { model_type: "piper", model_id: voice.id } },
      {
        then: () => handleVoiceSettingChange('voice', voice.id),
        failed: (message) => showMessage?.(
          message
            ? t("settingsSections.voice.voiceInstallFailed", { name: voice.name, error: message })
            : t("settingsSections.voice.voiceInstallNotReady", { name: voice.name }),
          "error",
        ),
      },
    );
  };
  const startPluginThenChoose = async (voice) => {
    setStartingFor(voice.id);
    try {
      await startPlugin("audio_foundry");
      await onReloadVoices?.();
      handleVoiceSettingChange('voice', voice.id);
    } catch (error) {
      showMessage?.(
        t("settingsSections.voice.audioFoundryStartFailed", { name: voice.name, error: error?.message || "" }),
        "error",
      );
    } finally {
      setStartingFor(null);
    }
  };

  const voiceChip = (voice, unavailableLabel) => {
    const isAvailable = voice.available !== false;
    const isSelected = voiceSettings.voice === voice.id;
    const own = isSavedVoiceId(voice.id);
    const installing = voiceInstall.waiting?.key === voice.id;
    const starting = startingFor === voice.id;
    // Commercial-safe models refuses this voice's license: nothing to install.
    const refused = !isAvailable && voice.commercial_blocked;
    const busy = Boolean(voiceInstall.waiting) || Boolean(startingFor);
    let label = isAvailable ? voice.name : unavailableLabel;
    let hint = "";
    if (installing) {
      const percent = voiceDownload?.is_downloading ? Math.round(voiceDownload.progress || 0) : 0;
      label = t("settingsSections.voice.voiceInstalling", { name: voice.name, percent });
    } else if (starting) {
      label = t("settingsSections.voice.audioFoundryStarting", { name: voice.name });
    } else if (refused) {
      hint = voice.commercial_block_reason || "";
    } else if (!isAvailable) {
      hint = own
        ? t("settingsSections.voice.pressToStartAudioFoundry")
        : t("settingsSections.voice.pressToInstallVoice", { name: voice.name });
    }
    const press = () => {
      if (isAvailable) handleVoiceSettingChange('voice', voice.id);
      else if (busy || refused) return;
      else if (own) startPluginThenChoose(voice);
      else installThenChoose(voice);
    };
    const chip = (
      <Chip
        key={voice.id}
        label={label}
        size="small"
        color={isSelected ? 'primary' : 'default'}
        icon={installing || starting ? <CircularProgress size={12} /> : undefined}
        onClick={press}
        variant={isSelected ? 'filled' : 'outlined'}
        disabled={!voiceSettings.ttsEnabled || refused || (!isAvailable && busy && !installing && !starting)}
        sx={{
          '& .MuiChip-label': {
            color: isSelected ? 'inherit' : 'text.secondary'
          },
        }}
      />
    );
    return hint ? (
      <Tooltip key={voice.id} title={hint}>
        <span>{chip}</span>
      </Tooltip>
    ) : chip;
  };

  return (
    <>
      {isVoiceLoading && (
        <Box sx={{ display: 'flex', justifyContent: 'center', py: 2 }}>
          <CircularProgress />
        </Box>
      )}

      {voiceError && (
        <MuiAlert severity="error" sx={{ mb: 2 }}>
          {voiceError}
        </MuiAlert>
      )}

      {!isVoiceLoading && !voiceError && whisperCliMissing && (
        <>
          <MuiAlert
            severity="info"
            sx={{ mb: pendingManual ? 1 : 2 }}
            action={
              <Tooltip title={installTooltip}>
                <span>
                  <Button
                    color="inherit"
                    size="small"
                    startIcon={isInstallingWhisper ? <CircularProgress size={16} color="inherit" /> : <FileDownloadIcon />}
                    onClick={installWhisperCpp}
                    disabled={isInstallingWhisper}
                  >
                    {isInstallingWhisper ? t("settingsSections.voice.building") : t("settingsSections.voice.installWhisper")}
                  </Button>
                </span>
              </Tooltip>
            }
          >
            {t("settingsSections.voice.whisperMissing")}
          </MuiAlert>
          {pendingManual && (
            <MuiAlert severity="warning" sx={{ mb: 2 }}>
              <Typography variant="body2" sx={{ mb: 1 }}>{pendingManual.reason}</Typography>
              <Box
                sx={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 1,
                  p: 1,
                  borderRadius: 1,
                  bgcolor: 'action.hover',
                  fontFamily: 'monospace',
                  fontSize: '0.8rem',
                  overflowX: 'auto',
                }}
              >
                <Box component="code" sx={{ flex: 1, whiteSpace: 'pre' }}>
                  {pendingManual.command}
                </Box>
                <Tooltip title={t("settingsSections.voice.copyCommand")}>
                  <Button
                    size="small"
                    color="inherit"
                    startIcon={<ContentCopyIcon fontSize="small" />}
                    onClick={() => onCopyWhisperCommand?.(pendingManual.command)}
                    sx={{ flexShrink: 0 }}
                  >
                    {t("settingsSections.voice.copy")}
                  </Button>
                </Tooltip>
              </Box>
            </MuiAlert>
          )}
        </>
      )}

      {/* Speech model: its weights arrive only through this Install */}
      {!isVoiceLoading && !voiceError && voiceStatus && voiceStatus.speech_model_installed === false && (
        <MuiAlert
          severity="warning"
          sx={{ mb: 2 }}
          action={
            <Button
              color="inherit"
              size="small"
              startIcon={isInstallingWhisper ? <CircularProgress size={16} color="inherit" /> : <FileDownloadIcon />}
              onClick={installWhisperSpeechModel}
              disabled={isInstallingWhisper}
            >
              {t("settingsSections.voice.install")}
            </Button>
          }
        >
          {t("settingsSections.voice.speechModelMissing")}
        </MuiAlert>
      )}

      {/* FFmpeg Warning */}
      {!isVoiceLoading && !voiceError && voiceStatus && voiceStatus.ffmpeg_available === false && (
        <MuiAlert severity="warning" sx={{ mb: 2 }}>
          {t("settingsSections.voice.ffmpegMissing")}
        </MuiAlert>
      )}

      {/* Voice Model Installation Alert */}
      {!isVoiceLoading && !voiceError && voiceModelsStatus && voiceModelsStatus.installed_count === 0 && (
        <MuiAlert
          severity="warning"
          sx={{ mb: 2 }}
          action={
            <Button
              color="inherit"
              size="small"
              startIcon={isInstallingVoice ? <CircularProgress size={16} color="inherit" /> : <FileDownloadIcon />}
              onClick={installDefaultVoiceModel}
              disabled={isInstallingVoice}
            >
              {isInstallingVoice ? t("settingsSections.voice.installing") : t("settingsSections.voice.install")}
            </Button>
          }
        >
          {t("settingsSections.voice.noVoiceModels")}
        </MuiAlert>
      )}

      {/* Show install option in header area if some but not all models installed */}
      {!isVoiceLoading && !voiceError && voiceModelsStatus && voiceModelsStatus.installed_count > 0 && !voiceModelsStatus.models?.find(m => m.voice_id === 'libritts')?.installed && (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 2 }}>
          <Typography variant="body2" sx={{ color: "text.secondary" }}>
            {t("settingsSections.voice.libriTtsMissing")}
          </Typography>
          <Chip
            label={isInstallingVoice ? t("settingsSections.voice.installing") : t("settingsSections.voice.installLibriTts")}
            size="small"
            color="primary"
            variant="outlined"
            icon={isInstallingVoice ? <CircularProgress size={14} /> : <FileDownloadIcon sx={{ fontSize: 16 }} />}
            onClick={installDefaultVoiceModel}
            disabled={isInstallingVoice}
            sx={{ cursor: isInstallingVoice ? 'wait' : 'pointer' }}
          />
        </Box>
      )}

      {!isVoiceLoading && !voiceError && (
        <>
          {/* Main Controls */}
          <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', mb: 3 }}>
            <SettingChip
              label={t("settingsSections.voice.textToSpeech")}
              on={voiceSettings.ttsEnabled}
              onToggle={() => handleVoiceSettingChange('ttsEnabled', !voiceSettings.ttsEnabled)}
            />
            <SettingChip
              label={t("settingsSections.voice.microphone")}
              on={voiceSettings.micEnabled}
              onToggle={() => handleVoiceSettingChange('micEnabled', !voiceSettings.micEnabled)}
            />
            <SettingChip
              label={t("settingsSections.voice.narrateButtons")}
              on={voiceSettings.showNarrateButtons !== false}
              onToggle={() => handleVoiceSettingChange('showNarrateButtons', voiceSettings.showNarrateButtons === false)}
            />
          </Box>

          {/* Voice, Quality, and Audio in Grid */}
          <Grid container spacing={1.5} sx={{ mb: 3 }}>
            {/* Voice Selection */}
            <Grid size={12}>
              <Typography variant="body2" sx={{ color: "text.primary", mb: 0.5, fontSize: '0.75rem' }}>{t("common.voice")}</Typography>
              {(myVoices.length > 0 || ownVoiceGone) && (
                <Box sx={{ mb: 1 }}>
                  <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mb: 0.5 }}>
                    {t("settingsSections.voice.myVoices")}
                  </Typography>
                  <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap', alignItems: 'center' }}>
                    {ownVoiceGone && (
                      <Chip
                        label={t("settingsSections.voice.myVoiceGone", { name: savedVoiceClipName(voiceSettings.voice) })}
                        size="small"
                        color="primary"
                        variant="filled"
                        disabled
                      />
                    )}
                    {myVoices.map((voice) => voiceChip(
                      voice,
                      t("settingsSections.voice.myVoiceNeedsPlugin", { name: voice.name }),
                    ))}
                  </Box>
                  {ownVoiceGone && (
                    <Typography variant="caption" sx={{ color: "warning.main", display: "block", mt: 0.5 }}>
                      {t("settingsSections.voice.myVoiceGoneHelp")}
                    </Typography>
                  )}
                  {ownVoiceStopped && (
                    <Typography variant="caption" sx={{ color: "warning.main", display: "block", mt: 0.5 }}>
                      {t("settingsSections.voice.myVoiceStoppedHelp", { name: chosenVoice.name })}
                    </Typography>
                  )}
                  <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mt: 1, mb: 0.5 }}>
                    {t("settingsSections.voice.builtInVoices")}
                  </Typography>
                </Box>
              )}
              <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap', alignItems: 'center' }}>
                {builtInVoices.map((voice) => voiceChip(
                  voice,
                  t("settingsSections.voice.voiceNotInstalled", { name: voice.name }),
                ))}
                <Chip
                  label={isVoiceTestPlaying ? "..." : t("settingsSections.voice.test")}
                  onClick={() => testVoice(voiceSettings.voice)}
                  disabled={!voiceSettings.ttsEnabled || isVoiceTestPlaying}
                  size="small"
                  color={isVoiceTestPlaying ? "default" : "primary"}
                  variant={isVoiceTestPlaying ? "filled" : "outlined"}
                  sx={{ ml: 0.5 }}
                />
              </Box>
              <SystemVoiceRow replyVoice={chosenVoice} />
              <SingInVoiceSetting />
              <Typography variant="caption" sx={{ color: "text.secondary", display: "block" }}>
                <Trans
                  i18nKey="settingsSections.voice.audioStudioHint"
                  components={{ audioLink: <Link component={RouterLink} to="/audio" /> }}
                />
              </Typography>
            </Grid>

            {/* Quality and Audio in same row */}
            <Grid size={6}>
              <Typography variant="body2" sx={{ color: "text.primary", mb: 0.5, fontSize: '0.75rem' }}>{t("settingsSections.voice.quality")}</Typography>
              <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap' }}>
                <Chip
                  label={t("settingsSections.voice.low")}
                  size="small"
                  color={voiceSettings.recordingQuality === 'low' ? 'primary' : 'default'}
                  onClick={() => handleVoiceSettingChange('recordingQuality', 'low')}
                  variant={voiceSettings.recordingQuality === 'low' ? 'filled' : 'outlined'}
                  sx={{
                    '& .MuiChip-label': {
                      color: voiceSettings.recordingQuality === 'low' ? 'inherit' : 'text.secondary'
                    }
                  }}
                />
                <Chip
                  label={t("settingsSections.voice.medium")}
                  size="small"
                  color={voiceSettings.recordingQuality === 'medium' ? 'primary' : 'default'}
                  onClick={() => handleVoiceSettingChange('recordingQuality', 'medium')}
                  variant={voiceSettings.recordingQuality === 'medium' ? 'filled' : 'outlined'}
                  sx={{
                    '& .MuiChip-label': {
                      color: voiceSettings.recordingQuality === 'medium' ? 'inherit' : 'text.secondary'
                    }
                  }}
                />
                <Chip
                  label={t("settingsSections.voice.high")}
                  size="small"
                  color={voiceSettings.recordingQuality === 'high' ? 'primary' : 'default'}
                  onClick={() => handleVoiceSettingChange('recordingQuality', 'high')}
                  variant={voiceSettings.recordingQuality === 'high' ? 'filled' : 'outlined'}
                  sx={{
                    '& .MuiChip-label': {
                      color: voiceSettings.recordingQuality === 'high' ? 'inherit' : 'text.secondary'
                    }
                  }}
                />
              </Box>
            </Grid>

            <Grid size={6}>
              <Typography variant="body2" sx={{ color: "text.primary", mb: 0.5, fontSize: '0.75rem' }}>{t("settingsSections.voice.audio")}</Typography>
              <Box sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap' }}>
                <SettingChip
                  label={t("settingsSections.voice.gain")}
                  on={voiceSettings.autoGainControl}
                  onToggle={() => handleVoiceSettingChange('autoGainControl', !voiceSettings.autoGainControl)}
                />
                <SettingChip
                  label={t("settingsSections.voice.noise")}
                  on={voiceSettings.noiseSuppression}
                  onToggle={() => handleVoiceSettingChange('noiseSuppression', !voiceSettings.noiseSuppression)}
                />
                <SettingChip
                  label={t("settingsSections.voice.echo")}
                  on={voiceSettings.echoCancellation}
                  onToggle={() => handleVoiceSettingChange('echoCancellation', !voiceSettings.echoCancellation)}
                />
              </Box>
            </Grid>
          </Grid>

          {/* Speech recognition model; re-read after each status load */}
          <Box sx={{ mb: 3 }}>
            <SpeechModelSelect
              reloadKey={voiceStatus}
              onManageModels={onManageVoiceModels}
              showMessage={showMessage}
            />
          </Box>

          {/* Listening: mic button mode, speech detection, wake phrase */}
          <VoiceListeningSettings
            settings={voiceSettings}
            onChange={handleVoiceSettingChange}
            systemName={systemName}
          />
        </>
      )}
    </>
  );
};

export default VoiceSettingsContent;
