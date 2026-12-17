// frontend/src/components/jobs/NewJobDialog.jsx
//
// New Job: what to make, every setting it takes with its default, and when to
// run it. The features and their settings come from /api/night-shift/kinds, so
// one the backend can schedule shows here without a change to this file. Image
// and video use their own editors, which know each model's sizes and lengths;
// Text, Code file and CSV file jobs for a project use TaskActionModal. Work
// that needs its whole page (a batch with its LoRAs, a training run) is linked
// at the bottom.
import React, { useEffect, useMemo, useState } from "react";
import PropTypes from "prop-types";
import { Link as RouterLink } from "react-router-dom";
import { Alert, Box, Link, ListSubheader, MenuItem, Stack, TextField, Typography } from "@mui/material";
import ImageJobModal from "./ImageJobModal";
import JobEditorDialog, { fieldSx } from "./JobEditorDialog";
import JobFields from "./JobFields";
import VideoJobModal from "./VideoJobModal";
import { formOf, problemWith, writeFields } from "./fieldValues";
import { IMAGE_TOOL } from "./imageJob";
import { VIDEO_TOOL } from "./videoJob";
import TaskActionModal from "../modals/TaskActionModal";
import { getScheduleKinds } from "../../api/nightShiftService";
import { useUiTranslation } from "../../i18n";

// Jobs that can belong to a project, client or website and follow a prompt rule.
const PROJECT_TYPES = ["content_generation", "code_generation", "file_generation"];
const PROJECT_LABELS = {
  content_generation: "jobs.newJob.project.text",
  code_generation: "jobs.newJob.project.code",
  file_generation: "jobs.newJob.project.csv",
};

// Features whose prompt makes one item each and that have no quantity of their own.
const COUNTED = new Set(["music"]);

const EDITORS = { image: [ImageJobModal, IMAGE_TOOL], video: [VideoJobModal, VIDEO_TOOL] };

const NewJobDialog = ({ open, initialType, defaults, onClose, onSaved, taskModalProps }) => {
  const { t } = useUiTranslation();
  const [kinds, setKinds] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const [type, setType] = useState(initialType || "");
  const [prompt, setPrompt] = useState("");
  const [form, setForm] = useState({});

  useEffect(() => {
    if (!open) return undefined;
    let live = true;
    setType(initialType || "");
    setPrompt("");
    setPicked(false);
    setLoadError(null);
    getScheduleKinds()
      .then((list) => {
        if (!live) return;
        setKinds(list);
        setType((current) => current || list.find((k) => !k.page_only)?.id || PROJECT_TYPES[0]);
      })
      .catch((e) => {
        if (!live) return;
        setLoadError(e?.message || String(e));
        setType((current) => current || PROJECT_TYPES[0]);
      });
    return () => {
      live = false;
    };
  }, [open, initialType]);

  const features = useMemo(() => (kinds || []).filter((k) => !k.page_only), [kinds]);
  const pages = (kinds || []).filter((k) => k.page_only);
  const feature = features.find((k) => k.id === type) || null;
  const fields = useMemo(() => feature?.fields || [], [feature]);
  useEffect(() => setForm(formOf(fields)), [fields]);

  // The draft an image or video editor opens on. It is made once per choice:
  // the editor holds what is typed from then on.
  const [draft, setDraft] = useState(null);
  const [template, setTemplate] = useState(null);
  const [picked, setPicked] = useState(false);
  const pick = (next) => {
    setPicked(true);
    setType(next);
    setDraft(null);
    setTemplate(null);
  };
  useEffect(() => {
    if (!open) {
      setDraft(null);
      setTemplate(null);
      return;
    }
    if (EDITORS[type]) {
      setDraft((current) => current || {
        draft: true,
        type: "tool_call",
        name: "",
        workflow_config_parsed: { request: { tool_name: EDITORS[type][1], parameters: prompt ? { prompt } : {} } },
      });
    } else if (PROJECT_TYPES.includes(type)) {
      setTemplate((current) => current || { type, description: prompt });
    }
  }, [open, type, prompt]);

  const plainDraft = useMemo(() => ({ draft: true, name: "" }), []);

  if (!open || !type) return null;

  const header = (
    <>
      {loadError && <Alert severity="error" sx={{ py: 0 }}>{t("jobs.schedule.loadFailed", { error: loadError })}</Alert>}
      <TextField
        select
        size="small"
        label={t("jobs.schedule.feature")}
        value={feature || PROJECT_TYPES.includes(type) ? type : ""}
        onChange={(e) => pick(e.target.value)}
        slotProps={{ htmlInput: { "data-testid": "new-job-type" } }}
        sx={{ ...fieldSx, mt: 0.75 }}
      >
        {features.map((k) => (
          <MenuItem key={k.id} value={k.id} data-testid={`new-job-type-${k.id}`}>{k.label}</MenuItem>
        ))}
        <ListSubheader>{t("jobs.newJob.project.heading")}</ListSubheader>
        {PROJECT_TYPES.map((id) => (
          <MenuItem key={id} value={id} data-testid={`new-job-type-${id}`}>{t(PROJECT_LABELS[id])}</MenuItem>
        ))}
      </TextField>
    </>
  );

  const footer = pages.length > 0 && (
    <Box>
      <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 0.5 }}>
        {t("jobs.newJob.onPages")}
      </Typography>
      <Stack direction="row" useFlexGap spacing={1.5} sx={{ flexWrap: "wrap" }}>
        {pages.map((k) => (
          <Link key={k.id} component={RouterLink} to={k.page} onClick={onClose} variant="caption">{k.label}</Link>
        ))}
      </Stack>
    </Box>
  );

  if (PROJECT_TYPES.includes(type)) {
    // Opened from a project, client or website page: that page's records are filled in.
    const fromLink = Boolean(defaults) && !picked;
    if (!fromLink && !template) return null;
    return (
      <TaskActionModal
        {...taskModalProps}
        open
        onClose={onClose}
        taskData={fromLink ? null : template}
        defaults={defaults}
        header={header}
        onPromptChange={setPrompt}
      />
    );
  }

  if (EDITORS[type]) {
    const Editor = EDITORS[type][0];
    return draft && (
      <Editor
        key={type}
        open
        task={draft}
        onClose={onClose}
        onSaved={onSaved}
        onPromptChange={setPrompt}
        header={header}
        footer={footer}
      />
    );
  }

  return (
    <JobEditorDialog
      open
      task={plainDraft}
      testId="new-job"
      settingsDirty
      problem={!prompt.trim() ? t("jobs.jobEditor.needsPrompt") : problemWith(fields, form, t)}
      // Only what differs from a default is sent; the feature fills in the rest.
      buildRequest={() => writeFields({}, fields, form)}
      asNewJob={(options, name) => ({ feature: type, prompt: prompt.trim(), options, name })}
      countable={COUNTED.has(type)}
      header={header}
      footer={footer}
      onClose={onClose}
      onSaved={onSaved}
    >
      {({ readOnly }) => (
        <>
          <TextField
            size="small"
            multiline
            minRows={3}
            maxRows={12}
            label={t("jobs.schedule.prompt")}
            placeholder={feature?.hint || ""}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            slotProps={{ input: { readOnly }, htmlInput: { "data-testid": "new-job-prompt" }, inputLabel: { shrink: true } }}
            sx={fieldSx}
          />
          <JobFields
            fields={fields}
            form={form}
            onChange={(name, value) => setForm((prev) => ({ ...prev, [name]: value }))}
            readOnly={readOnly}
          />
        </>
      )}
    </JobEditorDialog>
  );
};

NewJobDialog.propTypes = {
  open: PropTypes.bool.isRequired,
  initialType: PropTypes.string,
  defaults: PropTypes.object,
  onClose: PropTypes.func.isRequired,
  onSaved: PropTypes.func,
  // What TaskActionModal needs to save a Text, Code file or CSV file job.
  taskModalProps: PropTypes.object,
};

export default NewJobDialog;
