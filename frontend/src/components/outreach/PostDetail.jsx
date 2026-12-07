// One post to a connected account, as the Outreach page's Draft card shows it:
// what will be sent and where, then what a person can still do with it.
// Waiting: approve, edit, reject or cancel. Going out: cancel. Finished: open
// it on the platform, or delete it there where the provider can.
import React, { useState } from "react";
import { Alert, Box, Button, Chip, Link, Paper, Stack, Typography } from "@mui/material";
import {
  Cancel as CancelIcon,
  CheckCircle as CheckCircleIcon,
  DoNotDisturb as DoNotDisturbIcon,
  Edit as EditIcon,
  OpenInNew as OpenInNewIcon,
} from "@mui/icons-material";
import EditPublishDialog from "../connections/EditPublishDialog";
import RejectPublishDialog from "../connections/RejectPublishDialog";
import { draftedBy, editedFieldWords } from "../connections/publishEdit";
import { ConfirmActionDialog, StatusPill } from "../settings/ui";
import { STATUS_TONE, deleteOnPlatform, statusLabel } from "../social/platformRules";
import {
  approvePublish,
  cancelPublish,
  deletePublishRemote,
  rejectPublish,
} from "../../api/connectionsService";
import { uiLocale, useUiTranslation } from "../../i18n";
import { fullDateTime, relativeAge } from "../../utils/relativeAge";

const CANCELLABLE = new Set(["awaiting_approval", "queued", "scheduled"]);

const formatAt = (iso) => (iso ? new Date(iso).toLocaleString(uiLocale()) : "");

const PostDetail = ({ record, spec, connection, accountLabel, onChanged, onInfo, onError }) => {
  const { t } = useUiTranslation();
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const platformLabel = spec?.label || record.platform;
  const waiting = record.status === "awaiting_approval";
  const removal = deleteOnPlatform(record, spec?.capabilities);
  const drafted = draftedBy(record);
  const scheduledAhead = record.scheduled_at && new Date(record.scheduled_at).getTime() > Date.now();

  const run = async (action, done) => {
    setBusy(true);
    try {
      const result = await action();
      onInfo?.(typeof done === "function" ? done(result) : done);
    } catch (err) {
      onError?.(err?.message || String(err));
    } finally {
      setBusy(false);
      setRejecting(false);
      setDeleting(false);
      await onChanged?.();
    }
  };

  const editedFields = editedFieldWords(record);

  return (
    <Box sx={{ p: 1.5, display: "flex", flexDirection: "column", gap: 1.25, height: "100%", minHeight: 0, overflowY: "auto" }}>
      <Stack direction="row" spacing={0.75} sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 0.5 }}>
        <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>{accountLabel}</Typography>
        <Chip size="small" variant="outlined" label={platformLabel} />
        <StatusPill label={statusLabel(record, platformLabel)} tone={STATUS_TONE[record.status] || "neutral"} />
        {record.visibility && <Chip size="small" variant="outlined" label={record.visibility} />}
        {record.ai_disclosure && <Chip size="small" variant="outlined" label={t("approvals.publishes.aiLabel")} />}
        {Object.entries(record.post_options || {}).map(([name, value]) => (
          <Chip key={name} size="small" variant="outlined" label={`${name}: ${value}`} />
        ))}
        <Box sx={{ flex: 1 }} />
        <Typography variant="body2" sx={{ fontWeight: 600 }}>{relativeAge(record.created_at)}</Typography>
        <Typography variant="caption" sx={{ color: "text.secondary" }}>{fullDateTime(record.created_at)}</Typography>
      </Stack>

      {drafted && waiting && <Alert severity="info" sx={{ py: 0.5 }}>{t("approvals.publishes.draftedReview", { drafted })}</Alert>}

      {record.title && <Typography variant="subtitle2">{record.title}</Typography>}
      <Paper variant="outlined" sx={{ p: 1.5, whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
        <Typography variant="body2">{record.body || t("social.posts.noText")}</Typography>
        {record.link_url && (
          <Typography variant="caption" sx={{ display: "block", mt: 1, wordBreak: "break-all" }}>
            <Link href={record.link_url} target="_blank" rel="noopener noreferrer">{record.link_url}</Link>
          </Typography>
        )}
      </Paper>

      <Stack direction="row" spacing={2} sx={{ flexWrap: "wrap", rowGap: 0.25 }}>
        <Typography variant="caption" sx={{ color: "text.secondary" }}>
          {t("approvals.publishes.requestedBy", { source: record.requested_by, when: relativeAge(record.created_at) })}
        </Typography>
        {record.scheduled_at && (
          <Typography variant="caption" sx={{ color: "text.secondary" }}>
            {t("approvals.publishes.scheduledAt", { when: formatAt(record.scheduled_at) })}
            {" · "}
            {record.scheduled_natively ? t("social.posts.byPlatform", { platform: platformLabel }) : t("social.posts.byGuaardvark")}
          </Typography>
        )}
        {record.edited_at && (
          <Typography variant="caption" sx={{ color: "text.secondary" }}>
            {editedFields
              ? t("approvals.publishes.editedWithFields", { when: relativeAge(record.edited_at), fields: editedFields })
              : t("approvals.publishes.edited", { when: relativeAge(record.edited_at) })}
          </Typography>
        )}
        {!!record.media_refs?.length && (
          <Typography variant="caption" sx={{ color: "text.secondary" }}>
            {t("approvals.publishes.mediaItems", { count: record.media_refs.length })}
          </Typography>
        )}
      </Stack>

      {record.error_message && (
        <Alert severity={record.status === "failed" ? "error" : "info"} sx={{ py: 0.5 }}>
          {record.status === "rejected" ? t("approvals.publishes.reason", { reason: record.error_message }) : record.error_message}
        </Alert>
      )}

      {waiting && (
        <Typography variant="caption" sx={{ color: "text.secondary" }}>
          {scheduledAhead
            ? t("approvals.publishes.approveSchedules", { when: formatAt(record.scheduled_at), account: accountLabel })
            : t("approvals.publishes.approveSends", { account: accountLabel })}
        </Typography>
      )}

      <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 1 }}>
        {waiting && (
          <>
            <Button
              variant="contained"
              startIcon={<CheckCircleIcon />}
              disabled={busy}
              onClick={() => run(() => approvePublish(record.id, record.revision ?? 0), t("approvals.publishes.approvedDone"))}
            >
              {t("approvals.publishes.approve")}
            </Button>
            <Button variant="outlined" startIcon={<EditIcon />} disabled={busy} onClick={() => setEditing(true)}>
              {t("approvals.publishes.edit")}
            </Button>
            <Button color="error" startIcon={<CancelIcon />} disabled={busy} onClick={() => setRejecting(true)}>
              {t("approvals.publishes.reject")}
            </Button>
          </>
        )}
        {CANCELLABLE.has(record.status) && !record.scheduled_natively && (
          <Button
            startIcon={<DoNotDisturbIcon />}
            disabled={busy}
            onClick={() => run(() => cancelPublish(record.id), t("approvals.publishes.cancelledDone"))}
          >
            {t("approvals.publishes.cancel")}
          </Button>
        )}
        {record.remote_url && (
          <Button
            component="a"
            href={record.remote_url}
            target="_blank"
            rel="noopener noreferrer"
            startIcon={<OpenInNewIcon />}
          >
            {t("social.posts.openOn", { platform: platformLabel })}
          </Button>
        )}
        {removal.show && (
          <Button color="error" disabled={busy || !removal.ok} title={removal.reason || ""} onClick={() => setDeleting(true)}>
            {t("social.posts.deleteOnPlatform")}
          </Button>
        )}
      </Stack>

      <EditPublishDialog
        open={editing}
        record={editing ? record : null}
        spec={spec || null}
        connection={connection || null}
        accountLabel={accountLabel}
        onClose={() => setEditing(false)}
        onSaved={async () => {
          setEditing(false);
          onInfo?.(t("approvals.publishes.savedWaiting"));
          await onChanged?.();
        }}
      />
      <RejectPublishDialog
        open={rejecting}
        record={rejecting ? record : null}
        busy={busy}
        onCancel={() => setRejecting(false)}
        onConfirm={(reason) => run(() => rejectPublish(record.id, reason), t("approvals.publishes.rejectedDone"))}
      />
      <ConfirmActionDialog
        open={deleting}
        title={t("social.posts.deleteTitle", { platform: platformLabel })}
        description={record.status === "scheduled" ? t("social.posts.deleteScheduled") : t("social.posts.deletePosted")}
        facts={[
          { label: t("social.posts.factAccount"), value: accountLabel },
          { label: t("social.posts.factText"), value: (record.title || record.body || "").slice(0, 120) || t("social.posts.noText") },
        ]}
        confirmLabel={t("social.posts.deleteOnPlatform")}
        busy={busy}
        onConfirm={() => run(() => deletePublishRemote(record.id), (result) => result?.message || t("social.posts.deletedOnPlatform"))}
        onClose={() => setDeleting(false)}
      />
    </Box>
  );
};

export default PostDetail;
