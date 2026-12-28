import React, { useRef, useState } from "react";
import { Alert, Box, Button, Chip, CircularProgress, IconButton, Stack, Tooltip } from "@mui/material";
import CloseIcon from "@mui/icons-material/Close";
import FileOpenIcon from "@mui/icons-material/FileOpen";
import SaveAltIcon from "@mui/icons-material/SaveAlt";
import { useUiTranslation } from "../../i18n";
import { useSnackbar } from "./SnackbarProvider";
import {
  TEMPLATE_FILE_ACCEPT,
  checkProjectTemplate,
  fetchProjectTemplate,
  readTemplateFile,
  saveTemplateFile,
} from "../../api/projectTemplateService";

/**
 * "Save as template": downloads the open project as a template file.
 * `beforeSave` may return false to stop the save (unsaved edits the person keeps).
 */
export function SaveTemplateButton({ kind, id, disabled = false, beforeSave, label = false }) {
  const { t } = useUiTranslation();
  // Null outside a SnackbarProvider (a component rendered on its own in a test).
  const showMessage = useSnackbar()?.showMessage || (() => {});
  const [busy, setBusy] = useState(false);

  const save = async () => {
    if (beforeSave && (await beforeSave()) === false) return;
    setBusy(true);
    try {
      const { template, filename } = await fetchProjectTemplate(kind, id);
      saveTemplateFile(template, filename);
      showMessage(t("projectTemplates.saved", { filename }), "success");
    } catch (e) {
      showMessage(e?.response?.data?.error || e.message || t("projectTemplates.saveFailed"), "error");
    } finally {
      setBusy(false);
    }
  };

  if (label) {
    return (
      <Tooltip title={t("projectTemplates.saveTooltip")}>
        <span>
          <Button size="small" startIcon={<SaveAltIcon />} onClick={save} disabled={disabled || busy}
            data-testid="save-template">
            {t("projectTemplates.save")}
          </Button>
        </span>
      </Tooltip>
    );
  }
  return (
    <Tooltip title={t("projectTemplates.saveTooltip")}>
      <span>
        <IconButton size="small" aria-label={t("projectTemplates.save")} onClick={save} disabled={disabled || busy}
          data-testid="save-template">
          <SaveAltIcon fontSize="small" />
        </IconButton>
      </span>
    </Tooltip>
  );
}

/**
 * "Load template": picks a file and has the backend read it. `onLoaded`
 * receives the checked template, or null when the person takes it off again.
 * A file that cannot be used is answered here, in the backend's own sentence,
 * and nothing reaches `onLoaded`. `loaded` is the template in use, shown with
 * what this machine will do differently (`notices`).
 */
export function LoadTemplateButton({ kind, loaded, onLoaded, disabled = false, fullWidth = false, summary }) {
  const { t } = useUiTranslation();
  const inputRef = useRef(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState(null);
  const [notices, setNotices] = useState([]);

  const pick = async (file) => {
    if (inputRef.current) inputRef.current.value = "";
    if (!file) return;
    setProblem(null);
    setBusy(true);
    try {
      let data;
      try {
        data = await readTemplateFile(file);
      } catch {
        setProblem(t("projectTemplates.notATemplate", { filename: file.name }));
        return;
      }
      const checked = await checkProjectTemplate(kind, data);
      setNotices(checked.notices || []);
      onLoaded(checked.template, checked);
    } catch (e) {
      setProblem(e?.response?.data?.error || e.message || t("projectTemplates.loadFailed"));
    } finally {
      setBusy(false);
    }
  };

  const clear = () => {
    setNotices([]);
    setProblem(null);
    onLoaded(null, null);
  };

  return (
    <Box>
      <Stack direction="row" spacing={1} useFlexGap sx={{ alignItems: "center", flexWrap: "wrap" }}>
        <Tooltip title={t("projectTemplates.loadTooltip")}>
          <span style={fullWidth ? { display: "block", width: "100%" } : undefined}>
            <Button
              component="label" variant="outlined" disabled={disabled || busy} fullWidth={fullWidth}
              startIcon={busy ? <CircularProgress size={16} /> : <FileOpenIcon />}
              sx={{ justifyContent: "flex-start" }} data-testid="load-template"
            >
              {t("projectTemplates.load")}
              <input ref={inputRef} type="file" hidden accept={TEMPLATE_FILE_ACCEPT}
                onChange={(e) => pick(e.target.files?.[0])} />
            </Button>
          </span>
        </Tooltip>
        {loaded && (
          <Chip
            size="small" data-testid="loaded-template"
            label={summary || t("projectTemplates.using", { name: loaded.name })}
            onDelete={clear}
            deleteIcon={<CloseIcon titleAccess={t("projectTemplates.remove")} />}
          />
        )}
      </Stack>
      {problem && (
        <Alert severity="error" sx={{ mt: 1 }} onClose={() => setProblem(null)} data-testid="template-problem">
          {problem}
        </Alert>
      )}
      {loaded && notices.map((notice) => (
        <Alert key={notice} severity="info" sx={{ mt: 1 }} data-testid="template-notice">{notice}</Alert>
      ))}
    </Box>
  );
}
