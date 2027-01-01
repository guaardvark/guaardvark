// A press that was refused because a model is not installed: the reason, an
// Install button, and the same press sent again once the download ends.
import React, { useEffect, useRef, useState } from "react";
import { Alert, Button } from "@mui/material";
import { useModelDownloadsStore } from "../../stores/useModelDownloadsStore";
import { useUiTranslation } from "../../i18n";

/** The refusal of a 409 that names a model to install, or null. */
export const missingModelOf = (error) => {
  const data = error?.response?.data;
  if (error?.response?.status !== 409 || !data?.missing_model) return null;
  return { message: data.error, model: data.missing_model, install: data.install || null };
};

export default function MissingModelAlert({ need, onInstalled, onClose }) {
  const { t } = useUiTranslation();
  const kind = need.install?.kind;
  const version = useModelDownloadsStore((s) => (kind ? s.versions[kind] || 0 : 0));
  const downloading = useModelDownloadsStore((s) => Boolean(kind && s.statuses[kind]?.is_downloading));
  const failed = useModelDownloadsStore((s) => (kind ? s.statuses[kind]?.status === "failed" : false));
  const progress = useModelDownloadsStore((s) => Math.round((kind && s.statuses[kind]?.progress) || 0));
  const refusals = useModelDownloadsStore((s) => (kind ? s.refusals[kind]?.n || 0 : 0));
  const from = useRef(null);
  const refusedBefore = useRef(refusals);
  const [asked, setAsked] = useState(false);
  const done = useRef(onInstalled);
  done.current = onInstalled;

  // The downloader counts every download it ends; ours ended when the count moved on.
  useEffect(() => {
    if (from.current == null || version <= from.current || downloading) return;
    from.current = null;
    setAsked(false);
    if (!failed) done.current?.();
  }, [version, downloading, failed]);

  // A download that could not start offers Install again. One that starts after all (Network Access
  // turned on from the notice) is still ours.
  useEffect(() => {
    if (from.current == null) return;
    if (refusals > refusedBefore.current) setAsked(false);
    else if (downloading) setAsked(true);
    refusedBefore.current = refusals;
  }, [refusals, downloading]);

  const install = () => {
    const { body } = need.install;
    from.current = version;
    refusedBefore.current = refusals;
    setAsked(true);
    useModelDownloadsStore.getState().installAll(kind, [
      { body, name: need.model, status: { current_model: body.model_id || body.model_path || body.model } },
    ]);
  };

  return (
    <Alert
      severity="warning"
      onClose={asked ? undefined : onClose}
      data-testid="take-needs-model"
      action={need.install ? (
        <Button color="inherit" size="small" disabled={asked} onClick={install}>
          {asked ? `${t("longTake.needsModel.installing")}${downloading && progress ? ` ${progress}%` : ""}` : t("longTake.needsModel.install", { model: need.model })}
        </Button>
      ) : null}
    >
      {need.message}
      {asked ? ` ${t("longTake.needsModel.thenContinues")}` : ""}
    </Alert>
  );
}
