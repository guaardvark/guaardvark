// frontend/src/components/jobs/ExactRequest.jsx
//
// The request a job was saved with, every key, as the backend shows it
// (request_raw from GET /api/jobs/<id>/settings: credentials masked, long
// blobs left out). Folded away until opened; read-only, with a Copy button.
// Given `value` it shows that; given only `jobId` it reads it when opened.
import React, { useEffect, useState } from "react";
import PropTypes from "prop-types";
import { Box, Collapse, LinearProgress } from "@mui/material";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import ActionButton from "../settings/ui/ActionButton";
import { Hint } from "../settings/ui/SettingsCluster";
import { getJobSettings } from "../../api/jobsService";
import { formatUiError } from "../../utils/uiError";
import { useUiTranslation } from "../../i18n";

const ExactRequest = ({ value, jobId, testId }) => {
  const { t } = useUiTranslation();
  const [open, setOpen] = useState(false);
  const [fetched, setFetched] = useState(undefined);
  const [error, setError] = useState(null);
  const [copied, setCopied] = useState(false);
  const [copyFailed, setCopyFailed] = useState(false);

  useEffect(() => {
    setFetched(undefined);
    setError(null);
    setCopied(false);
    setCopyFailed(false);
  }, [jobId, value]);

  const shown = value !== undefined ? value : fetched;

  useEffect(() => {
    if (!open || value !== undefined || !jobId || fetched !== undefined) return undefined;
    let live = true;
    getJobSettings(jobId)
      .then((data) => live && setFetched(data?.request_raw ?? null))
      .catch((e) => {
        if (!live) return;
        setError(formatUiError(e?.response?.data?.error) || e?.message || String(e));
        setFetched(null);
      });
    return () => {
      live = false;
    };
  }, [open, value, jobId, fetched]);

  if (value === null || (value === undefined && !jobId)) return null;

  const text = shown == null ? "" : JSON.stringify(shown, null, 2);
  // navigator.clipboard needs https or localhost; on a plain-http LAN address fall back to a selected hidden textarea.
  const copyWithSelection = () => {
    const box = document.createElement("textarea");
    box.value = text;
    box.setAttribute("readonly", "");
    box.style.position = "fixed";
    box.style.opacity = "0";
    document.body.appendChild(box);
    box.select();
    try {
      return document.execCommand("copy");
    } catch {
      return false;
    } finally {
      document.body.removeChild(box);
    }
  };
  const copy = async () => {
    let ok = false;
    try {
      await navigator.clipboard.writeText(text);
      ok = true;
    } catch {
      ok = copyWithSelection();
    }
    setCopied(ok);
    setCopyFailed(!ok);
  };

  return (
    <Box data-testid={`${testId}-exact`}>
      <ActionButton
        kind="link"
        onClick={() => setOpen((was) => !was)}
        aria-expanded={open}
        endIcon={<ExpandMoreIcon fontSize="small" sx={{ transform: open ? "rotate(180deg)" : "none", transition: "transform 0.15s" }} />}
        sx={{ ml: -0.75 }}
      >
        {t("jobs.settings.exactRequest")}
      </ActionButton>
      <Collapse in={open} unmountOnExit>
        <Box sx={{ display: "flex", flexDirection: "column", gap: 0.75, pt: 0.5 }}>
          <Hint>{t("jobs.settings.exactRequestHelp")}</Hint>
          {shown === undefined && !error && <LinearProgress />}
          {error && <Hint sx={{ color: "error.main" }}>{t("jobs.settings.exactRequestFailed", { error })}</Hint>}
          {shown === null && !error && <Hint>{t("jobs.settings.none")}</Hint>}
          {shown != null && (
            <>
              <Box
                component="pre"
                data-testid={`${testId}-exact-json`}
                sx={{
                  m: 0, p: 1, maxHeight: 320, overflow: "auto", borderRadius: 1, bgcolor: "action.hover",
                  fontFamily: "monospace", fontSize: "0.75rem", lineHeight: 1.45, whiteSpace: "pre-wrap",
                  wordBreak: "break-word",
                }}
              >
                {text}
              </Box>
              <Box>
                <ActionButton onClick={copy} data-testid={`${testId}-exact-copy`}>
                  {copied ? t("jobs.settings.copied") : t("jobs.settings.copy")}
                </ActionButton>
                {copyFailed && <Hint sx={{ color: "error.main" }}>{t("jobs.settings.copyUnavailable")}</Hint>}
              </Box>
            </>
          )}
        </Box>
      </Collapse>
    </Box>
  );
};

ExactRequest.propTypes = {
  // undefined: read it by jobId when opened; null: the job has none (nothing is drawn).
  value: PropTypes.any,
  jobId: PropTypes.string,
  testId: PropTypes.string.isRequired,
};

export default ExactRequest;
