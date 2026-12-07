// frontend/src/components/settings/SyncPreflightNotice.jsx
// Master: what a sync from this machine will and will not carry, read before
// starting one (GET /api/interconnector/sync/inventory?view=preflight). Lists
// tracked files that stay behind with the rule that stops each, and files on
// disk that are not committed.

import React, { useCallback, useEffect, useState } from "react";
import {
  Alert,
  AlertTitle,
  Box,
  Button,
  CircularProgress,
  Collapse,
  IconButton,
  Typography,
} from "@mui/material";
import { Refresh as RefreshIcon } from "@mui/icons-material";
import * as interconnectorApi from "../../api/interconnectorService";
import { useUiTranslation } from "../../i18n";

const SHOWN = 200;

const FileList = ({ title, section }) => {
  if (!section || !section.count) return null;
  const files = (section.files || []).slice(0, SHOWN);
  return (
    <Box sx={{ mt: 1.5 }}>
      <Typography variant="subtitle2">{`${title}: ${section.count}`}</Typography>
      <Box
        component="ul"
        sx={{ m: 0, pl: 2.5, maxHeight: 220, overflowY: "auto", fontFamily: "monospace", fontSize: 12 }}
      >
        {files.map((item) => {
          const path = typeof item === "string" ? item : item.path;
          return (
            <li key={path}>
              {path}
              {item.reason ? ` (${item.reason})` : ""}
            </li>
          );
        })}
      </Box>
      {section.count > files.length && (
        <Typography variant="caption" color="text.secondary">
          {`+${section.count - files.length}`}
        </Typography>
      )}
    </Box>
  );
};

const SyncPreflightNotice = ({ refreshKey }) => {
  const { t } = useUiTranslation();
  const [check, setCheck] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await interconnectorApi.getSyncPreflight();
      setCheck(res?.data || res);
    } catch (err) {
      setError(err?.message || String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load, refreshKey]);

  if (error) {
    return (
      <Alert severity="warning" sx={{ mb: 2 }} action={<Button color="inherit" size="small" onClick={load}>{t("settingsInterconnector.preflight.retry")}</Button>}>
        {t("settingsInterconnector.preflight.failed", { error })}
      </Alert>
    );
  }
  if (!check || !check.will_send) {
    return loading ? <CircularProgress size={18} sx={{ mb: 2 }} /> : null;
  }

  const warnings = (check.warnings || []).filter((w) => w.level === "warning");
  const notes = (check.warnings || []).filter((w) => w.level !== "warning");
  const line = (w) =>
    t(`settingsInterconnector.preflight.codes.${w.code}`, {
      n: w.count,
      names: (w.names || []).slice(0, 8).join(", ") + ((w.names || []).length > 8 ? ` +${w.names.length - 8}` : ""),
      defaultValue: w.message,
    });

  return (
    <Alert
      severity={check.ok ? "info" : "warning"}
      sx={{ mb: 2 }}
      action={
        <Box display="flex" alignItems="center">
          <Button color="inherit" size="small" onClick={() => setOpen((v) => !v)}>
            {open ? t("settingsInterconnector.preflight.hide") : t("settingsInterconnector.preflight.details")}
          </Button>
          <IconButton color="inherit" size="small" onClick={load} disabled={loading} aria-label={t("settingsInterconnector.preflight.recheck")}>
            {loading ? <CircularProgress size={16} color="inherit" /> : <RefreshIcon fontSize="small" />}
          </IconButton>
        </Box>
      }
    >
      <AlertTitle>
        {check.ok
          ? t("settingsInterconnector.preflight.titleOk", { n: check.will_send.count })
          : t("settingsInterconnector.preflight.titleWarn", { n: check.will_send.count })}
      </AlertTitle>
      {warnings.map((w) => (
        <Typography key={w.code} variant="body2">{line(w)}</Typography>
      ))}
      <Collapse in={open} unmountOnExit>
        {notes.map((w) => (
          <Typography key={w.code} variant="body2" color="text.secondary">{line(w)}</Typography>
        ))}
        <FileList title={t("settingsInterconnector.preflight.uncommittedNotSent")} section={check.uncommitted_not_sent} />
        <FileList title={t("settingsInterconnector.preflight.uncommittedSent")} section={check.uncommitted_sent_from_disk} />
        <FileList title={t("settingsInterconnector.preflight.trackedNotSent")} section={check.tracked_not_sent} />
        <FileList title={t("settingsInterconnector.preflight.modified")} section={check.modified_not_committed} />
        <FileList title={t("settingsInterconnector.preflight.ignoredSent")} section={check.ignored_sent_from_disk} />
      </Collapse>
    </Alert>
  );
};

export default SyncPreflightNotice;
