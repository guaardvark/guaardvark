// frontend/src/components/jobs/JobSettingsModal.jsx
//
// Any job opened from the Jobs page that has no editor of its own: its exact
// settings (GET /api/jobs/<id>/settings). A job that can be started from its
// saved request is edited here, a finished image or video batch included (it
// runs again as a new job); a render batch the Jobs page cannot remake opens
// its page filled in; the rest are shown as they ran. Every one shows the
// request it was saved with under "Exact request".
import React, { useEffect, useMemo, useState } from "react";
import PropTypes from "prop-types";
import { Alert, LinearProgress } from "@mui/material";
import JobEditorDialog from "./JobEditorDialog";
import JobFields from "./JobFields";
import { changedNames, formOf, problemWith, writeFields } from "./fieldValues";
import { Hint } from "../settings/ui/SettingsCluster";
import { getJobSettings } from "../../api/jobsService";
import { formatUiError } from "../../utils/uiError";
import { useUiTranslation } from "../../i18n";

const pathWith = ({ path, query }) => {
  const params = new URLSearchParams(Object.entries(query || {}).map(([k, v]) => [k, String(v)])).toString();
  return params ? `${path}?${params}` : path;
};

const JobSettingsModal = ({ row, onClose, onSaved, onRemove }) => {
  const { t } = useUiTranslation();
  const [settings, setSettings] = useState(null);
  const [form, setForm] = useState({});
  const [loadError, setLoadError] = useState(null);
  const jobId = row?.id || null;

  useEffect(() => {
    if (!jobId) return undefined;
    let live = true;
    setSettings(null);
    setForm({});
    setLoadError(null);
    getJobSettings(jobId)
      .then((data) => {
        if (!live) return;
        setSettings(data);
        setForm(formOf(data.fields || []));
      })
      .catch((e) => live && setLoadError(formatUiError(e?.response?.data?.error) || e?.message || String(e)));
    return () => {
      live = false;
    };
  }, [jobId]);

  // The dialog reads a scheduler row; a job from its own page is given that shape.
  const task = useMemo(() => (row ? row.task || {
    name: row.title, status: row.status, error_message: row.error, thumb: row.thumb,
  } : null), [row]);
  if (!row) return null;

  const fields = settings?.fields || [];
  const job = settings?.job || null;
  const isTool = job?.type === "tool_call";
  const isBatch = job?.type === "image_batch" || job?.type === "video_batch";
  const base = (isTool ? job?.request?.parameters : job?.request) || {};
  const changed = changedNames(fields, form);

  const buildRequest = () => {
    const written = writeFields(base, fields, form);
    // Parts of the request that only held for it as it was sent (a page's copy of its form).
    if (changed.length) (job.stale_on_edit || []).forEach((key) => delete written[key]);
    return isTool ? { ...job.request, parameters: written } : written;
  };

  return (
    <JobEditorDialog
      open
      task={task}
      testId="job-settings"
      kindLine={row.kindLabel}
      settingsDirty={changed.length > 0}
      problem={job ? problemWith(fields, form, t) : null}
      buildRequest={job ? buildRequest : undefined}
      asNewJob={job ? (request, name) => (isTool
        ? { tool: request.tool_name, arguments: request.parameters, name }
        : { type: job.type, variant: job.variant, path: job.path, request, name }) : undefined}
      adjustLink={settings?.adjust ? {
        to: pathWith(settings.adjust), label: t(job ? "jobs.settings.adjustOnPage" : "jobs.settings.adjust"),
      } : null}
      againLabel={isBatch ? t("jobs.settings.runAgain") : undefined}
      exactRequest={settings?.request_raw ?? null}
      outputLink={settings?.page ? { to: settings.page, label: t("jobs.settings.openPage") } : null}
      onClose={onClose}
      onSaved={onSaved}
      onRemove={onRemove}
    >
      {({ readOnly }) => (
        <>
          {loadError && <Alert severity="error" sx={{ py: 0 }}>{t("jobs.settings.loadFailed", { error: loadError })}</Alert>}
          {!settings && !loadError && <LinearProgress />}
          {settings && fields.length === 0 && (
            <Hint>{t(settings.no_settings === "kind" ? "jobs.settings.noneForKind" : "jobs.settings.none")}</Hint>
          )}
          {fields.length > 0 && (
            <JobFields
              fields={fields}
              form={form}
              onChange={(name, value) => setForm((prev) => ({ ...prev, [name]: value }))}
              readOnly={readOnly || !job}
            />
          )}
        </>
      )}
    </JobEditorDialog>
  );
};

JobSettingsModal.propTypes = {
  row: PropTypes.object,
  onClose: PropTypes.func.isRequired,
  onSaved: PropTypes.func,
  onRemove: PropTypes.func,
};

export default JobSettingsModal;
