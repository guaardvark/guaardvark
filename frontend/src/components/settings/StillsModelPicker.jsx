import React from "react";
import { FormControl, FormHelperText, InputLabel, LinearProgress, MenuItem, Select, Tooltip } from "@mui/material";
import { useTranslation } from "react-i18next";
import { useDownloadStatus, useInstallThen } from "../../stores/useModelDownloadsStore";

// The list before Settings has read the server's (or when it sends none).
const FALLBACK_PROFILES = [
  { id: "zimage-turbo", name: "Z-Image Turbo" },
  { id: "flux-dev", name: "FLUX.1 Dev" },
  { id: "krea2-turbo", name: "Krea 2 Turbo" },
  { id: "sdxl-legacy", name: "SDXL (Legacy)" },
];

/**
 * The Stills model select. A ComfyUI model that is not installed
 * (`installed === false`, `install_id` from the server) is installed first and
 * saved once it is ready; if the install cannot start or does not finish, the
 * old choice stays and the reason is shown. `onSave(id)` saves a choice,
 * `reload()` reads the profiles again after a download.
 */
export default function StillsModelPicker({ value, profiles, onSave, reload, showMessage }) {
  const { t } = useTranslation();
  const list = profiles?.length ? profiles : FALLBACK_PROFILES;
  const download = useDownloadStatus("video");
  const install = useInstallThen({
    isReady: (item) => list.some((p) => p.id === item.key && p.installed !== false),
    reload,
  });
  const waiting = install.waiting;

  const choose = (id) => {
    const profile = list.find((p) => p.id === id);
    if (!profile || profile.installed !== false || !profile.install_id) {
      onSave(id);
      return;
    }
    const name = profile.name || profile.id;
    install.start(
      { kind: "video", key: id, name, body: { model_id: profile.install_id } },
      {
        then: () => onSave(id),
        failed: (message) =>
          showMessage?.(
            message
              ? t("settings.generationPanel.stillsInstallFailed", {
                  name,
                  error: message,
                })
              : t("settings.generationPanel.stillsInstallNotReady", { name }),
            "error",
          ),
      },
    );
  };

  const percent = download?.is_downloading ? Math.round(download.progress || 0) : 0;
  const installing = waiting
    ? t("settings.generationPanel.stillsInstalling", {
        name: waiting.name,
        percent,
      })
    : "";
  return (
    <Tooltip title={installing} disableHoverListener={!waiting}>
      <FormControl size="small" className="grow">
        <InputLabel id="media-stills-label">{t("settings.generationPanel.stills")}</InputLabel>
        <Select
          labelId="media-stills-label"
          label={t("settings.generationPanel.stills")}
          value={waiting ? waiting.key : value || "auto"}
          disabled={Boolean(waiting)}
          onChange={(e) => choose(e.target.value)}
          renderValue={waiting ? () => installing : undefined}
        >
          {[
            // Saves "auto": Auto picks render by card size again, the way
            // back once a model has been chosen.
            { id: "auto", name: t("settings.generationPanel.auto") },
            ...list,
          ].map((p) => (
            <MenuItem key={p.id} value={p.id}>
              {p.name || p.id}
              {p.recommended ? " ★" : ""}
              {p.deprecated ? ` ${t("settings.generationPanel.legacy")}` : ""}
              {p.installed === false ? ` ${t("settings.generationPanel.notInstalled")}` : ""}
            </MenuItem>
          ))}
        </Select>
        {waiting && (
          // The select is too narrow for the whole line: it is repeated under it.
          <FormHelperText component="div" data-testid="stills-install-progress">
            {installing}
            <LinearProgress variant="determinate" value={percent} sx={{ mt: 0.5 }} />
          </FormHelperText>
        )}
      </FormControl>
    </Tooltip>
  );
}
