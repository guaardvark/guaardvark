// Library folders (Settings > Knowledge): folders Guaardvark may read where they
// are. Adding one is the consent for it and everything under it; chat can then
// find files by name, search inside them and read them without asking again.
// Nothing is copied or indexed.
import React, { useCallback, useEffect, useRef, useState } from "react";
import { Box, IconButton, TextField, Tooltip, Typography } from "@mui/material";
import CloseIcon from "@mui/icons-material/Close";
import RefreshIcon from "@mui/icons-material/Refresh";
import { Line, Hint, StatusPill, ActionButton } from "./ui";
import { useUiTranslation } from "../../i18n";
import { uiLocale } from "../../i18n";

const api = async (path, options) => {
  const res = await fetch(`/api/library${path}`, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body?.message || body?.error || res.statusText);
  return body?.data || body;
};

const fmtBytes = (n) => {
  if (!n) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.min(units.length - 1, Math.floor(Math.log(n) / Math.log(1024)));
  return `${(n / 1024 ** i).toFixed(i ? 1 : 0)} ${units[i]}`;
};

const LibraryFoldersControl = ({ showMessage }) => {
  const { t } = useUiTranslation();
  const [folders, setFolders] = useState(null);
  const [path, setPath] = useState("");
  const [busy, setBusy] = useState(false);
  const timer = useRef(null);

  const load = useCallback(async () => {
    try {
      setFolders((await api("/folders")).folders || []);
    } catch {
      setFolders([]);
    }
  }, []);

  useEffect(() => {
    load();
    return () => clearTimeout(timer.current);
  }, [load]);

  const scanning = (folders || []).some((f) => f.scanning || f.scan_state === "scanning" || f.scan_state === "pending");
  useEffect(() => {
    if (!scanning) return undefined;
    timer.current = setTimeout(load, 2500);
    return () => clearTimeout(timer.current);
  }, [scanning, folders, load]);

  const add = async () => {
    if (!path.trim()) return;
    setBusy(true);
    try {
      await api("/folders", { method: "POST", body: JSON.stringify({ path: path.trim() }) });
      setPath("");
      await load();
    } catch (e) {
      showMessage?.(t("settingsSections.libraryFolders.addFailed", { error: e.message || e }), "error");
    } finally {
      setBusy(false);
    }
  };

  const remove = async (folder) => {
    try {
      await api(`/folders/${folder.id}`, { method: "DELETE" });
      await load();
    } catch (e) {
      showMessage?.(t("settingsSections.libraryFolders.removeFailed", { error: e.message || e }), "error");
    }
  };

  const rescan = async (folder) => {
    try {
      await api(`/folders/${folder.id}/rescan`, { method: "POST" });
      await load();
    } catch (e) {
      showMessage?.(t("settingsSections.libraryFolders.rescanFailed", { error: e.message || e }), "error");
    }
  };

  if (folders === null) return null;

  return (
    <Box sx={{ width: "100%" }}>
      {folders.map((f) => {
        const working = f.scanning || f.scan_state === "scanning" || f.scan_state === "pending";
        return (
          <Line key={f.id}>
            <Typography variant="body2" sx={{ fontFamily: "monospace", wordBreak: "break-all" }}>
              {f.path}
            </Typography>
            {working ? (
              <StatusPill label={t("settingsSections.libraryFolders.scanning")} tone="info" />
            ) : f.scan_state === "error" ? (
              <StatusPill label={t("settingsSections.libraryFolders.scanFailed")} tone="warn" tooltip={f.scan_error || ""} />
            ) : (
              <StatusPill
                tone="ok"
                label={t("settingsSections.libraryFolders.counts", {
                  files: (f.file_count || 0).toLocaleString(uiLocale()),
                  size: fmtBytes(f.total_bytes),
                })}
                tooltip={f.description || ""}
              />
            )}
            <Tooltip title={t("settingsSections.libraryFolders.rescanTooltip")}>
              <span>
                <IconButton size="small" onClick={() => rescan(f)} disabled={working} aria-label={t("settingsSections.libraryFolders.rescanTooltip")}>
                  <RefreshIcon fontSize="small" />
                </IconButton>
              </span>
            </Tooltip>
            <Tooltip title={t("settingsSections.libraryFolders.removeTooltip")}>
              <IconButton size="small" onClick={() => remove(f)} aria-label={t("settingsSections.libraryFolders.removeTooltip")}>
                <CloseIcon fontSize="small" />
              </IconButton>
            </Tooltip>
          </Line>
        );
      })}
      <Line>
        <TextField
          size="small"
          value={path}
          onChange={(e) => setPath(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && add()}
          placeholder={t("settingsSections.libraryFolders.pathPlaceholder")}
          sx={{ minWidth: 320, flex: 1 }}
          inputProps={{ "aria-label": t("settingsSections.libraryFolders.pathPlaceholder") }}
        />
        <ActionButton onClick={add} disabled={busy || !path.trim()} tooltip={t("settingsSections.libraryFolders.addTooltip")}>
          {t("settingsSections.libraryFolders.add")}
        </ActionButton>
      </Line>
      {folders.length === 0 && <Hint>{t("settingsSections.libraryFolders.empty")}</Hint>}
    </Box>
  );
};

export default LibraryFoldersControl;
