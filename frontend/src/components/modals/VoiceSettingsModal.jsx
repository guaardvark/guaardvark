// frontend/src/components/modals/VoiceSettingsModal.jsx
// Every voice setting in one dialog, a tab per part: the voice and how the mic
// listens, what this machine has installed and last heard, and a tab for each
// extension that brings voice settings of its own (extensions.js, voiceSettings).

import React, { Suspense, useEffect, useState } from "react";
import { Box, CircularProgress, Dialog, DialogTitle, DialogContent, Tab, Tabs } from "@mui/material";
import VoiceSettingsContent from "../settings/VoiceSettingsContent";
import VoiceStatusPanel from "../voice/VoiceStatusPanel";
import { extensionVoiceSettings } from "../../extensions";
import { useUiTranslation } from "../../i18n";

const CORE_TABS = ["voice", "status"];

const VoiceSettingsModal = ({
  open,
  onClose,
  initialTab,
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
  const extensionTabs = extensionVoiceSettings();
  const known = [...CORE_TABS, ...extensionTabs.map((tab) => tab.id)];
  const [tab, setTab] = useState("voice");
  // A link may name the tab to open on (/settings#settings-voice-<tab>).
  useEffect(() => {
    if (open) setTab(known.includes(initialTab) ? initialTab : "voice");
  }, [open, initialTab]);
  const ExtensionPanel = extensionTabs.find((entry) => entry.id === tab)?.component;

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth>
      <DialogTitle sx={{ pb: 0 }}>{t("dialogs.voiceSettings.title")}</DialogTitle>
      <Tabs value={tab} onChange={(_event, next) => setTab(next)} sx={{ px: 3 }} variant="scrollable" scrollButtons="auto">
        <Tab value="voice" label={t("dialogs.voiceSettings.tabs.voice")} />
        <Tab value="status" label={t("dialogs.voiceSettings.tabs.status")} />
        {extensionTabs.map((entry) => (
          <Tab key={entry.id} value={entry.id} label={entry.label} />
        ))}
      </Tabs>
      <DialogContent dividers sx={{ minHeight: 420 }}>
        {tab === "status" && <VoiceStatusPanel />}
        {ExtensionPanel && (
          <Suspense fallback={<Box sx={{ display: "flex", justifyContent: "center", py: 4 }}><CircularProgress size={24} /></Box>}>
            <ExtensionPanel showMessage={showMessage} />
          </Suspense>
        )}
        {tab === "voice" && (
        <VoiceSettingsContent
          voiceSettings={voiceSettings}
          availableVoices={availableVoices}
          voiceStatus={voiceStatus}
          voiceError={voiceError}
          isVoiceLoading={isVoiceLoading}
          isVoiceTestPlaying={isVoiceTestPlaying}
          isInstallingVoice={isInstallingVoice}
          isInstallingWhisper={isInstallingWhisper}
          voiceModelsStatus={voiceModelsStatus}
          handleVoiceSettingChange={handleVoiceSettingChange}
          installWhisperCpp={installWhisperCpp}
          installWhisperSpeechModel={installWhisperSpeechModel}
          installDefaultVoiceModel={installDefaultVoiceModel}
          testVoice={testVoice}
          systemName={systemName}
          whisperManualInstall={whisperManualInstall}
          onCopyWhisperCommand={onCopyWhisperCommand}
          onManageVoiceModels={onManageVoiceModels}
          onReloadVoices={onReloadVoices}
          showMessage={showMessage}
        />
        )}
      </DialogContent>
    </Dialog>
  );
};

export default VoiceSettingsModal;
