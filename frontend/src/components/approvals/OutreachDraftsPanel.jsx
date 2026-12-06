// Outreach drafts waiting for a person. Every draft waits here until someone
// approves it. An approved Reddit, YouTube or Facebook draft joins the posting
// queue and posts on its own, one at a time, as the posting limits allow; the
// agent drives its browser for it, which the Agent Screen shows. "Post now"
// sends one ahead of the queue. Approved Discord drafts are sent by the
// Discord bot.
import React, { useEffect, useState } from "react";
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Link,
  List,
  ListItemButton,
  ListItemText,
  ListSubheader,
  Paper,
  Stack,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import {
  Cancel as CancelIcon,
  CheckCircle as CheckCircleIcon,
  DesktopWindows as DesktopWindowsIcon,
} from "@mui/icons-material";
import { Link as RouterLink } from "react-router-dom";
import { approveDraft, postNow, rejectAllDrafts, rejectDraft } from "../../api/outreachService";
import ConfirmActionDialog from "../settings/ui/ConfirmActionDialog";
import { fullDateTime, relativeAge } from "../../utils/relativeAge";
import { usePendingApprovals } from "../../hooks/usePendingApprovals";
import OutreachDraftImage from "../outreach/OutreachDraftImage";
import { useAppStore } from "../../stores/useAppStore";
import { translate, useUiTranslation } from "../../i18n";
import { draftWords, shareDraftText, shareParts } from "../../utils/outreachDraftText";

// A draft's status as shown; the value from the API stays the one compared.
const draftStatusLabel = (status) =>
  ({
    candidate: translate("approvals.outreach.status.candidate"),
    drafted: translate("approvals.outreach.status.drafted"),
    approved: translate("approvals.outreach.status.approved"),
    rejected: translate("approvals.outreach.status.rejected"),
    processing: translate("approvals.outreach.status.processing"),
    submitting: translate("approvals.outreach.status.submitting"),
    posted: translate("approvals.outreach.status.posted"),
    aborted: translate("approvals.outreach.status.aborted"),
    unsupported: translate("approvals.outreach.status.unsupported"),
  })[status] ?? status;

const OutreachDraftsPanel = ({ drafts, waiting: waitingFromHook, loading, onChanged, showMessage }) => {
  const { t } = useUiTranslation();
  const [selectedId, setSelectedId] = useState(null);
  const [text, setText] = useState("");
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [confirmRejectAll, setConfirmRejectAll] = useState(false);
  const setAgentScreenOpen = useAppStore((s) => s.setAgentScreenOpen);
  // The queue's state lives in the shared approvals store, which fetches it
  // again whenever the backend announces a post starting or ending or a draft
  // changing.
  const { watched, refreshWatched } = usePendingApprovals();

  const waiting = watched?.waiting || waitingFromHook || [];
  const selected =
    (drafts || []).find((d) => d.id === selectedId) ||
    waiting.find((d) => d.id === selectedId) ||
    null;
  const isWaiting = selected?.status === "approved";
  // A share is edited as its title and its text, and stored back as one document.
  const share = shareParts(selected);

  // Reset the editable text only when another draft is picked, not on every poll.
  useEffect(() => {
    setTitle(share ? share.title : "");
    setText(share ? share.body : draftWords(selected));
    setError(null);
  }, [selectedId]);

  const editedDraftText = () => {
    if (share) {
      return title !== share.title || text !== share.body ? shareDraftText(share, { title, body: text }) : null;
    }
    return text !== draftWords(selected) ? text : null;
  };

  const act = async (approve) => {
    setBusy(true);
    setError(null);
    try {
      if (approve) {
        const row = await approveDraft(selected.id, editedDraftText());
        showMessage?.(t("approvals.outreach.approvedNext", { next: row?.next || "" }).trim());
      } else {
        await rejectDraft(selected.id);
        showMessage?.(t("approvals.outreach.rejected"));
      }
      setSelectedId(null);
      await Promise.all([onChanged?.(), refreshWatched()]);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const rejectAll = async () => {
    setBusy(true);
    setError(null);
    try {
      const out = await rejectAllDrafts("all");
      showMessage?.(
        out?.left
          ? t("outreach.rejectAllDialog.doneLeft", { count: out.rejected, left: out.left })
          : t("outreach.rejectAllDialog.done", { count: out?.rejected ?? 0 }),
      );
      setSelectedId(null);
    } catch (err) {
      showMessage?.(t("outreach.rejectAllDialog.failed", { error: err.message }), "error");
    } finally {
      setConfirmRejectAll(false);
      await Promise.all([onChanged?.(), refreshWatched()]);
      setBusy(false);
    }
  };

  const startPost = async () => {
    setBusy(true);
    setError(null);
    try {
      const out = await postNow(selected.id);
      showMessage?.(out?.message || t("approvals.outreach.postingInQueue"));
      await refreshWatched();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const renderItem = (d) => (
    <ListItemButton key={d.id} selected={selectedId === d.id} onClick={() => setSelectedId(d.id)}>
      <ListItemText
        primary={
          <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
            <Chip label={d.platform} size="small" variant="outlined" />
            <Typography variant="body2" noWrap sx={{ minWidth: 0 }}>
              {d.action}
            </Typography>
            {watched?.running?.event_id === d.id && <Chip label={t("approvals.outreach.postingChip")} size="small" color="info" />}
            <Box sx={{ flex: 1 }} />
            <Tooltip title={fullDateTime(d.created_at)}>
              <Typography variant="caption" noWrap sx={{ fontWeight: 600, flexShrink: 0 }}>
                {relativeAge(d.created_at)}
              </Typography>
            </Tooltip>
          </Stack>
        }
        secondary={
          <Typography
            variant="caption"
            sx={{ color: "text.secondary", display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical", overflow: "hidden" }}
          >
            {draftWords(d) || t("approvals.noText")}
          </Typography>
        }
      />
    </ListItemButton>
  );

  const renderList = () => {
    if (loading && !waiting.length) {
      return (
        <Box sx={{ display: "flex", justifyContent: "center", py: 6 }}>
          <CircularProgress />
        </Box>
      );
    }
    if (!drafts?.length && !waiting.length) {
      return (
        <Alert severity="info" sx={{ m: 2 }}>
          {t("approvals.outreach.empty")}
        </Alert>
      );
    }
    return (
      <List dense disablePadding sx={{ maxHeight: 520, overflowY: "auto" }}>
        <Box sx={{ display: "flex", justifyContent: "flex-end", px: 1, pt: 0.5 }}>
          <Tooltip title={t("outreach.queue.rejectAllTooltip")}>
            <span>
              <Button size="small" color="error" disabled={busy} onClick={() => setConfirmRejectAll(true)} sx={{ textTransform: "none" }}>
                {t("outreach.queue.rejectAll", { count: (drafts?.length || 0) + waiting.length })}
              </Button>
            </span>
          </Tooltip>
        </Box>
        {waiting.length > 0 && (
          <>
            <ListSubheader disableSticky>{t("approvals.outreach.queueHeading", { count: waiting.length })}</ListSubheader>
            {waiting.map(renderItem)}
          </>
        )}
        {drafts?.length > 0 && (
          <>
            <ListSubheader disableSticky>{t("approvals.outreach.waitingHeading", { count: drafts.length })}</ListSubheader>
            {drafts.map(renderItem)}
          </>
        )}
      </List>
    );
  };

  const renderPostNow = () => {
    const running = watched?.running;
    const runningThis = running?.event_id === selected.id;
    const last = watched?.last?.event_id === selected.id ? watched.last : null;
    const byApi = (watched?.api_platforms || []).includes((selected.platform || "").toLowerCase());
    // Why the queue is not posting this draft yet: a limit, a switch, a guard.
    const holdReason = selected.post_wait || selected.post_refusal;
    return (
      <>
        <Paper variant="outlined" sx={{ p: 2, mt: 2, whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
          <Typography variant="body2">{draftWords(selected) || t("approvals.noText")}</Typography>
          {share?.link && (
            <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mt: 1 }}>
              {t("social.postFields.link")}: {share.link}
            </Typography>
          )}
        </Paper>
        <Alert severity="info" icon={<DesktopWindowsIcon />} sx={{ mt: 2 }}>
          {byApi ? t("approvals.outreach.queueApiNote") : t("approvals.outreach.queueNote")}
        </Alert>
        {holdReason && !runningThis && (
          <Alert severity="warning" sx={{ mt: 1 }}>
            {t("approvals.outreach.queueHeld", { reason: holdReason })}
          </Alert>
        )}
        {runningThis && (
          <Alert
            severity="info"
            sx={{ mt: 1 }}
            action={
              byApi ? undefined : (
                <Button color="inherit" size="small" onClick={() => setAgentScreenOpen(true)}>
                  {t("approvals.outreach.openAgentScreen")}
                </Button>
              )
            }
          >
            {t("approvals.outreach.postingInQueue")}
          </Alert>
        )}
        {last && !runningThis && (
          <Alert severity={last.posted ? "success" : "warning"} sx={{ mt: 1 }}>
            {last.message}
          </Alert>
        )}
        {error && (
          <Alert severity="error" sx={{ mt: 2 }}>
            {error}
          </Alert>
        )}
        <Stack direction="row" spacing={1} sx={{ alignItems: "center", mt: 2 }}>
          <Button variant="outlined" disabled={busy || Boolean(running)} onClick={startPost}>
            {busy ? t("approvals.outreach.starting") : t("approvals.outreach.postNowApi")}
          </Button>
          <Button color="error" startIcon={<CancelIcon />} disabled={busy || runningThis} onClick={() => act(false)}>
            {t("approvals.outreach.reject")}
          </Button>
          <Box sx={{ flex: 1 }} />
          {running && !runningThis && (
            <Typography variant="caption" sx={{ color: "text.secondary" }}>
              {t("approvals.outreach.otherPosting", { id: running.event_id })}
            </Typography>
          )}
        </Stack>
      </>
    );
  };

  const renderDetail = () => {
    if (!selected) {
      return (
        <Typography variant="body2" sx={{ color: "text.secondary", p: 3 }}>
          {t("approvals.outreach.selectPrompt")}
        </Typography>
      );
    }
    return (
      <Box sx={{ p: 3 }}>
        <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap", mb: 1 }}>
          <Typography variant="h6">{selected.platform}</Typography>
          <Chip label={selected.action} size="small" variant="outlined" />
          <Chip label={draftStatusLabel(selected.status)} size="small" color={isWaiting ? "success" : "default"} />
          {selected.grade_score != null && (
            <Chip label={t("approvals.outreach.grade", { score: Number(selected.grade_score).toFixed(2) })} size="small" variant="outlined" />
          )}
          <Box sx={{ flex: 1 }} />
          <Typography variant="body2" sx={{ fontWeight: 600 }}>
            {t("outreach.draft.draftedAgo", { age: relativeAge(selected.created_at) })}
          </Typography>
          <Typography variant="caption" sx={{ color: "text.secondary" }}>
            {fullDateTime(selected.created_at)}
          </Typography>
        </Stack>
        {selected.target_url && (
          <Typography variant="body2" sx={{ mb: 2, wordBreak: "break-all" }}>
            <Link href={selected.target_url} target="_blank" rel="noopener noreferrer">
              {selected.target_url}
            </Link>
          </Typography>
        )}
        {selected.source?.material && (
          <Alert severity="info" icon={false} sx={{ py: 0.25, mb: 2 }}>
            <Typography variant="caption" sx={{ display: "block", fontWeight: 600 }}>
              {t("outreach.materials.picked", { title: selected.source.material.title })}
            </Typography>
            {selected.source.material.why && (
              <Typography variant="caption" sx={{ color: "text.secondary" }}>{selected.source.material.why}</Typography>
            )}
          </Alert>
        )}
        <OutreachDraftImage draft={selected} sx={{ mb: 2 }} />
        {isWaiting ? (
          renderPostNow()
        ) : (
          <>
            {share && (
              <TextField
                label={t("social.postFields.title")}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                fullWidth
                sx={{ mb: 2 }}
              />
            )}
            <TextField
              label={share ? t("social.postFields.text") : t("approvals.outreach.textLabel")}
              value={text}
              onChange={(e) => setText(e.target.value)}
              multiline
              minRows={5}
              fullWidth
            />
            {share?.link && (
              <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mt: 1, wordBreak: "break-all" }}>
                {t("social.postFields.link")}: {share.link}
              </Typography>
            )}
            {error && (
              <Alert severity="error" sx={{ mt: 2 }}>
                {error}
              </Alert>
            )}
            <Stack direction="row" spacing={1} sx={{ alignItems: "center", mt: 2 }}>
              <Button variant="contained" startIcon={<CheckCircleIcon />} disabled={busy || !(share ? title : text).trim()} onClick={() => act(true)}>
                {busy ? t("approvals.working") : t("approvals.outreach.approve")}
              </Button>
              <Button color="error" startIcon={<CancelIcon />} disabled={busy} onClick={() => act(false)}>
                {t("approvals.outreach.reject")}
              </Button>
              <Box sx={{ flex: 1 }} />
              <Link component={RouterLink} to="/outreach" variant="body2">
                {t("approvals.outreach.outreachPage")}
              </Link>
            </Stack>
            <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mt: 1 }}>
              {t("approvals.outreach.approveQueueNote")}
            </Typography>
          </>
        )}
      </Box>
    );
  };

  return (
    <Box sx={{ display: "flex", minHeight: 360 }}>
      <Box sx={{ width: 340, borderRight: 1, borderColor: "divider" }}>{renderList()}</Box>
      <Box sx={{ flex: 1, overflowY: "auto" }}>{renderDetail()}</Box>
      <ConfirmActionDialog
        open={confirmRejectAll}
        title={t("outreach.rejectAllDialog.title", { count: (drafts?.length || 0) + waiting.length })}
        description={t("outreach.rejectAllDialog.description")}
        facts={[
          { label: t("outreach.rejectAllDialog.waiting"), value: drafts?.length || 0 },
          { label: t("outreach.rejectAllDialog.approved"), value: waiting.length },
        ]}
        keeps={t("outreach.rejectAllDialog.keeps")}
        confirmLabel={t("outreach.rejectAllDialog.confirm")}
        busy={busy}
        onConfirm={rejectAll}
        onClose={() => setConfirmRejectAll(false)}
      />
    </Box>
  );
};

export default OutreachDraftsPanel;
