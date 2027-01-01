import React, { useState, useEffect, useCallback, useMemo } from "react";
import {
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  Button,
  Box,
  Stack,
  Chip,
  Typography,
  CircularProgress,
  LinearProgress,
  Alert,
  List,
  ListItemButton,
  ListItemText,
  Divider,
  IconButton,
  Tooltip,
} from "@mui/material";
import {
  Close as CloseIcon,
  CheckCircle as CheckCircleIcon,
  Cancel as CancelIcon,
  PlayArrow as PlayIcon,
  DoneAll as DoneAllIcon,
  ClearAll as ClearAllIcon,
  Refresh as RefreshIcon,
  BugReport as BugReportIcon,
} from "@mui/icons-material";
import CodeHighlighter from "../common/CodeHighlighter";
import { selfImprovementService } from "../../api/selfImprovementService";
import { FindingList } from "./InboundFindingList";
import { translate, useUiTranslation } from "../../i18n";

// severity → chip color. The backend uses critical/high/medium/low; anything else falls to default.
const SEVERITY_COLOR = {
  critical: "error",
  high: "error",
  medium: "warning",
  low: "info",
};

// status → chip color. "applied" is the happy ending, "rejected" the sad one.
const STATUS_COLOR = {
  proposed: "default",
  triaged: "info",
  approved: "primary",
  applied: "success",
  rejected: "error",
};

// "triaged" is offered only while some fix has that status.
const STATUS_FILTERS = ["all", "proposed", "triaged", "approved", "applied", "rejected"];

// How a waiting fix stands against today's code (the server's `freshness`).
// "current" gets no chip: it is the ordinary case.
const FRESHNESS_COLOR = {
  file_changed: "warning",
  out_of_date: "error",
  manual: "default",
};

// The server tested the fix in a scratch copy and it failed: nothing to approve.
const failedChecks = (fix) => fix?.checks?.state === "failed";

const freshnessOf = (fix) => fix?.freshness?.state || "current";

// The server's words for a severity or status it sends that this page has no name for.
const severityName = (severity) => translate(`settingsAccess.fixes.severityNames.${severity}`, { defaultValue: severity || "" });
const statusName = (status) => translate(`settingsAccess.fixes.filters.${status}`, { defaultValue: status || "" });
// Reasons whose sentence never varies are said in the page's language; the rest keep the server's sentence.
const freshnessDetail = (freshness) =>
  translate(`settingsAccess.fixes.freshnessDetail.${freshness?.reason}`, { defaultValue: freshness?.detail || "" });

function shortPath(fullPath) {
  if (!fullPath) return "";
  const parts = fullPath.split("/");
  return parts.length > 2 ? `…/${parts.slice(-2).join("/")}` : fullPath;
}

function formatRelative(iso) {
  if (!iso) return "";
  const then = new Date(iso).getTime();
  const diffSec = Math.floor((Date.now() - then) / 1000);
  if (diffSec < 60) return translate("settingsAccess.fixes.secondsAgo", { count: diffSec });
  if (diffSec < 3600) return translate("settingsAccess.fixes.minutesAgo", { count: Math.floor(diffSec / 60) });
  if (diffSec < 86400) return translate("settingsAccess.fixes.hoursAgo", { count: Math.floor(diffSec / 3600) });
  return translate("settingsAccess.fixes.daysAgo", { count: Math.floor(diffSec / 86400) });
}

import { useSnackbar } from "../common/SnackbarProvider";
import { ConfirmActionDialog } from "./ui";

export default function FixesModal({ open, onClose, showMessage }) {
  const { t } = useUiTranslation();
  const snackbar = useSnackbar();
  // Pending "apply" targets awaiting confirmation; null when the dialog is closed.
  const [confirmApply, setConfirmApply] = useState(null);
  // "rejectAll" | "rejectOutOfDate" | "clear" while that confirmation is open.
  const [confirmBulk, setConfirmBulk] = useState(null);
  const [fixes, setFixes] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [statusFilter, setStatusFilter] = useState("all");
  const [selectedId, setSelectedId] = useState(null);
  const [actionBusy, setActionBusy] = useState(false);
  // What the dialog is doing right now, so a click never disappears into
  // silence: { label, done, total } while a single or bulk action runs.
  const [progress, setProgress] = useState(null);
  // The last completed action, kept on screen until the next one starts.
  const [lastResult, setLastResult] = useState(null);
  // Server-side counts of what Reject all, Reject out of date and Clear act
  // on; the list holds only the newest 100 rows. null when they could not be read.
  const [serverCounts, setServerCounts] = useState(null);

  const fetchFixes = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [res, counts] = await Promise.all([
        selfImprovementService.listPendingFixes({ limit: 100 }),
        // A failed count falls back to the list's own numbers.
        Promise.resolve()
          .then(() => selfImprovementService.countWaitingFixes({ detail: true }))
          .catch(() => null),
      ]);
      const data = Array.isArray(res?.data) ? res.data : [];
      setFixes(data);
      setServerCounts(counts?.data ?? null);
    } catch (err) {
      setError(err?.message || t("settingsAccess.fixes.loadFailed"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open) {
      setSelectedId(null);
      setStatusFilter("all");
      return;
    }
    fetchFixes();
  }, [open, fetchFixes]);

  const filtered = useMemo(() => {
    if (statusFilter === "all") return fixes;
    return fixes.filter((f) => f.status === statusFilter);
  }, [fixes, statusFilter]);

  const selected = useMemo(
    () => fixes.find((f) => f.id === selectedId) || null,
    [fixes, selectedId],
  );

  const notify = (msg, sev = "success") => {
    const emit = showMessage || snackbar?.showMessage;
    if (emit) emit(msg, sev);
  };

  const ACTIONS = {
    approve: {
      progress: (fix) => t("settingsAccess.fixes.actions.approve.progress", { id: fix.id, path: fix.file_path || "" }),
      one: (id) => t("settingsAccess.fixes.actions.approve.one", { id }),
      many: (ok, total) => t("settingsAccess.fixes.actions.approve.many", { ok, total }),
      call: (id) => selfImprovementService.approveFix(id),
    },
    reject: {
      progress: (fix) => t("settingsAccess.fixes.actions.reject.progress", { id: fix.id, path: fix.file_path || "" }),
      one: (id) => t("settingsAccess.fixes.actions.reject.one", { id }),
      many: (ok, total) => t("settingsAccess.fixes.actions.reject.many", { ok, total }),
      call: (id) => selfImprovementService.rejectFix(id),
    },
    apply: {
      progress: (fix) => t("settingsAccess.fixes.actions.apply.progress", { id: fix.id, path: fix.file_path || "" }),
      one: (id) => t("settingsAccess.fixes.actions.apply.one", { id }),
      many: (ok, total) => t("settingsAccess.fixes.actions.apply.many", { ok, total }),
      // Only a single fix reaches here with a changed file, after its own
      // confirmation said so; bulk apply never includes one.
      call: (id, fix) => selfImprovementService.applyFix(id, {
        acceptChangedFile: freshnessOf(fix) === "file_changed",
      }),
    },
  };

  // Run one action over one or many fixes, sequentially, reporting progress
  // as it goes. Apply writes files one at a time on the backend anyway.
  const runAction = async (kind, targets) => {
    const action = ACTIONS[kind];
    const list = Array.isArray(targets) ? targets : [targets];
    if (!list.length) return;
    setActionBusy(true);
    setLastResult(null);
    const failures = [];
    let done = 0;
    for (const fix of list) {
      setProgress({
        label: action.progress(fix),
        done,
        total: list.length,
      });
      try {
        await action.call(fix.id, fix);
      } catch (err) {
        // A single Apply refused because the file changed after this list was read:
        // the list is read again below, and the fix then asks before it is applied.
        const changedSince = kind === "apply" && list.length === 1 && err?.data?.error?.code === "FIX_FILE_CHANGED";
        failures.push(changedSince
          ? t("settingsAccess.fixes.applyFileChangedSince", { id: fix.id })
          : `#${fix.id}: ${err?.message || t("settingsAccess.fixes.failedFallback")}`);
      }
      done += 1;
    }
    setProgress(null);
    await fetchFixes();
    const ok = list.length - failures.length;
    const summary = list.length === 1
      ? (failures.length ? failures[0] : action.one(list[0].id))
      : failures.length
        ? t("settingsAccess.fixes.withFailures", { summary: action.many(ok, list.length), failures: failures.join("; ") })
        : action.many(ok, list.length);
    setLastResult({ severity: failures.length ? (ok ? "warning" : "error") : "success", text: summary });
    notify(summary, failures.length ? "error" : "success");
    setActionBusy(false);
  };

  const handleApprove = (fix) => runAction("approve", fix);
  const handleReject = (fix) => runAction("reject", fix);
  const handleApply = (fix) => setConfirmApply([fix]);

  const proposedFixes = useMemo(
    () => fixes.filter((f) => f.status === "proposed" || f.status === "triaged"),
    [fixes],
  );
  const approvableFixes = useMemo(() => proposedFixes.filter((f) => !failedChecks(f)), [proposedFixes]);
  const approvedFixes = useMemo(() => fixes.filter((f) => f.status === "approved"), [fixes]);
  // Apply all takes only the fixes that still fit today's code. One written
  // for a file that has since changed is applied on its own, after a look.
  const applicableFixes = useMemo(
    () => approvedFixes.filter((f) => freshnessOf(f) === "current" && !failedChecks(f)),
    [approvedFixes],
  );
  const heldBackCount = approvedFixes.length - applicableFixes.length;
  const waitingFixes = useMemo(() => [...proposedFixes, ...approvedFixes], [proposedFixes, approvedFixes]);
  const outOfDateFixes = useMemo(
    () => waitingFixes.filter((f) => freshnessOf(f) === "out_of_date"),
    [waitingFixes],
  );
  const finishedFixes = useMemo(
    () => fixes.filter((f) => f.status === "applied" || f.status === "rejected"),
    [fixes],
  );
  // Reject all, Reject out of date and Clear act on the server, rows past the
  // newest 100 included, so their buttons show the server's count of what
  // they act on.
  const countOr = (key, shown) => (
    Number.isFinite(serverCounts?.[key]) ? Math.max(serverCounts[key], shown) : shown
  );
  const rejectAllCount = countOr("waiting", waitingFixes.length);
  const outOfDateCount = countOr("out_of_date", outOfDateFixes.length);
  const finishedCount = countOr("finished", finishedFixes.length);
  const notShownNote = (total, shown) => (total > shown ? (
    <Alert severity="info" variant="outlined">
      {t("settingsAccess.fixes.bulkNotShown", { count: total - shown })}
    </Alert>
  ) : null);

  // Reject all and Clear all are one request each: the server decides which
  // fixes they cover, so a list cut at 100 rows does not leave some behind.
  const runBulk = async (kind) => {
    setConfirmBulk(null);
    setActionBusy(true);
    setLastResult(null);
    let result;
    try {
      if (kind === "clear") {
        const res = await selfImprovementService.clearFinishedFixes();
        result = { severity: "success", text: t("settingsAccess.fixes.cleared", { count: res?.data?.cleared ?? 0 }) };
      } else {
        const res = await selfImprovementService.rejectAllFixes(
          kind === "rejectOutOfDate" ? { only: "out_of_date" } : {},
        );
        result = { severity: "success", text: t("settingsAccess.fixes.rejectedAll", { count: res?.data?.rejected ?? 0 }) };
      }
    } catch (err) {
      const key = kind === "clear" ? "settingsAccess.fixes.clearFailed" : "settingsAccess.fixes.rejectAllFailed";
      result = { severity: "error", text: t(key, { error: err?.message || t("settingsAccess.fixes.failedFallback") }) };
    }
    await fetchFixes();
    setLastResult(result);
    notify(result.text, result.severity);
    setActionBusy(false);
  };

  const selectedFreshness = freshnessOf(selected);
  const applyingChangedFile = confirmApply?.length === 1 && freshnessOf(confirmApply[0]) === "file_changed";

  return (
    <Dialog open={open} onClose={onClose} maxWidth="lg" fullWidth>
      <DialogTitle sx={{ display: "flex", alignItems: "center", gap: 1, pr: 6 }}>
        <BugReportIcon fontSize="small" />
        <Typography variant="h6" component="span">
          {t("settingsAccess.fixes.title")}
        </Typography>
        <Typography variant="caption" sx={{ color: "text.secondary", ml: 1 }}>
          {t("settingsAccess.fixes.total", { count: fixes.length })}
        </Typography>
        <Box sx={{ flex: 1 }} />
        <Tooltip title={t("settingsAccess.fixes.refresh")}>
          <span>
            <IconButton size="small" onClick={fetchFixes} disabled={loading}>
              <RefreshIcon fontSize="small" />
            </IconButton>
          </span>
        </Tooltip>
        <IconButton
          size="small"
          onClick={onClose}
          sx={{ position: "absolute", right: 8, top: 8 }}
        >
          <CloseIcon fontSize="small" />
        </IconButton>
      </DialogTitle>

      {(progress || lastResult) && (
        <Box sx={{ px: 3, pb: 1 }}>
          {progress && (
            <Box>
              <Typography variant="caption" sx={{ color: "text.secondary" }}>
                {t("settingsAccess.fixes.progress", { label: progress.label, done: progress.done + 1, total: progress.total })}
              </Typography>
              <LinearProgress
                variant={progress.total > 1 ? "determinate" : "indeterminate"}
                value={progress.total > 1 ? (100 * progress.done) / progress.total : undefined}
                sx={{ mt: 0.5 }}
              />
            </Box>
          )}
          {!progress && lastResult && (
            <Alert severity={lastResult.severity} onClose={() => setLastResult(null)} sx={{ py: 0 }}>
              {lastResult.text}
            </Alert>
          )}
        </Box>
      )}
      <DialogContent dividers sx={{ p: 0, height: "70vh", display: "flex", flexDirection: "column" }}>
        {/* Filter bar */}
        <Stack direction="row" spacing={1} sx={{ p: 1.5, borderBottom: 1, borderColor: "divider" }}>
          {STATUS_FILTERS.map((s) => {
            const count = s === "all" ? fixes.length : fixes.filter((f) => f.status === s).length;
            if (s === "triaged" && !count && statusFilter !== s) return null;
            return (
              <Chip
                key={s}
                label={t("settingsAccess.fixes.filterChip", {
                  status: {
                    all: t("settingsAccess.fixes.filters.all"),
                    proposed: t("settingsAccess.fixes.filters.proposed"),
                    triaged: t("settingsAccess.fixes.filters.triaged"),
                    approved: t("settingsAccess.fixes.filters.approved"),
                    applied: t("settingsAccess.fixes.filters.applied"),
                    rejected: t("settingsAccess.fixes.filters.rejected"),
                  }[s],
                  count,
                })}
                size="small"
                color={statusFilter === s ? "primary" : "default"}
                variant={statusFilter === s ? "filled" : "outlined"}
                onClick={() => setStatusFilter(s)}
                sx={{ textTransform: "capitalize" }}
              />
            );
          })}
        </Stack>

        {/* Main content — list + detail */}
        {loading ? (
          <Box sx={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center" }}>
            <CircularProgress size={32} />
          </Box>
        ) : error ? (
          <Alert severity="error" sx={{ m: 2 }}>{error}</Alert>
        ) : filtered.length === 0 ? (
          <Box sx={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center", p: 3 }}>
            <Typography variant="body2" sx={{ color: "text.secondary" }}>
              {fixes.length === 0
                ? t("settingsAccess.fixes.noFixesYet")
                : {
                    proposed: t("settingsAccess.fixes.noneWithStatus.proposed"),
                    triaged: t("settingsAccess.fixes.noneWithStatus.triaged"),
                    approved: t("settingsAccess.fixes.noneWithStatus.approved"),
                    applied: t("settingsAccess.fixes.noneWithStatus.applied"),
                    rejected: t("settingsAccess.fixes.noneWithStatus.rejected"),
                  }[statusFilter]}
            </Typography>
          </Box>
        ) : (
          <Box sx={{ flex: 1, display: "flex", minHeight: 0 }}>
            {/* Left — list */}
            <Box sx={{ width: 340, borderRight: 1, borderColor: "divider", overflowY: "auto" }}>
              <List disablePadding>
                {filtered.map((fix) => (
                  <React.Fragment key={fix.id}>
                    <ListItemButton
                      selected={selectedId === fix.id}
                      onClick={() => setSelectedId(fix.id)}
                    >
                      <ListItemText
                        primary={
                          <Stack direction="row" spacing={0.5} sx={{ alignItems: "center" }}>
                            <Chip
                              label={severityName(fix.severity)}
                              size="small"
                              color={SEVERITY_COLOR[fix.severity] || "default"}
                              sx={{ height: 18, fontSize: "0.65rem", textTransform: "uppercase" }}
                            />
                            <Typography variant="body2" noWrap sx={{ fontFamily: "monospace" }}>
                              {shortPath(fix.file_path)}
                            </Typography>
                          </Stack>
                        }
                        secondary={
                          <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
                            <Chip
                              label={statusName(fix.status)}
                              size="small"
                              color={STATUS_COLOR[fix.status] || "default"}
                              sx={{ height: 16, fontSize: "0.6rem" }}
                            />
                            {FRESHNESS_COLOR[freshnessOf(fix)] && (
                              <Chip
                                label={t(`settingsAccess.fixes.freshness.${freshnessOf(fix)}`)}
                                size="small"
                                variant="outlined"
                                color={FRESHNESS_COLOR[freshnessOf(fix)]}
                                sx={{ height: 16, fontSize: "0.6rem" }}
                              />
                            )}
                            {fix.freshness && failedChecks(fix) && (
                              <Chip
                                label={t("settingsAccess.fixes.checksFailedChip")}
                                size="small"
                                variant="outlined"
                                color="error"
                                sx={{ height: 16, fontSize: "0.6rem" }}
                              />
                            )}
                            <Typography variant="caption" sx={{ color: "text.secondary" }}>
                              {formatRelative(fix.created_at)}
                            </Typography>
                          </Stack>
                        }
                        slotProps={{
                          secondary: { component: "div" }
                        }}
                      />
                    </ListItemButton>
                    <Divider />
                  </React.Fragment>
                ))}
              </List>
            </Box>

            {/* Right — detail */}
            <Box sx={{ flex: 1, overflowY: "auto", p: 2 }}>
              {!selected ? (
                <Typography variant="body2" sx={{ color: "text.secondary", textAlign: "center", mt: 4 }}>
                  {t("settingsAccess.fixes.pickFix")}
                </Typography>
              ) : (
                <Stack spacing={2}>
                  <Box>
                    <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("settingsAccess.fixes.file")}</Typography>
                    <Typography variant="body2" sx={{ fontFamily: "monospace", wordBreak: "break-all" }}>
                      {selected.file_path}
                    </Typography>
                  </Box>

                  <Stack direction="row" spacing={1}>
                    <Chip
                      label={t("settingsAccess.fixes.severity", { severity: severityName(selected.severity) })}
                      size="small"
                      color={SEVERITY_COLOR[selected.severity] || "default"}
                    />
                    <Chip
                      label={t("settingsAccess.fixes.status", { status: statusName(selected.status) })}
                      size="small"
                      color={STATUS_COLOR[selected.status] || "default"}
                    />
                    {selected.run_id && (
                      <Chip label={t("settingsAccess.fixes.run", { id: selected.run_id })} size="small" variant="outlined" />
                    )}
                    {selected.inbound && (
                      <Chip
                        label={t("settingsAccess.fixes.inboundVerdict", { verdict: selected.inbound.verdict })}
                        size="small"
                        color={selected.inbound.verdict === "block" ? "error" : selected.inbound.verdict === "hold" ? "warning" : "success"}
                        variant="outlined"
                      />
                    )}
                  </Stack>

                  {selected.freshness && failedChecks(selected) && (
                    <Alert severity="error" variant="outlined">
                      {t("settingsAccess.fixes.checksFailed", { reason: selected.checks.reason })}
                    </Alert>
                  )}

                  {FRESHNESS_COLOR[selectedFreshness] && (
                    <Alert severity={selectedFreshness === "file_changed" ? "warning" : selectedFreshness === "out_of_date" ? "error" : "info"} variant="outlined">
                      {freshnessDetail(selected.freshness)}
                      {selected.freshness.file_modified_at
                        ? ` ${t("settingsAccess.fixes.fileModified", {
                            when: formatRelative(selected.freshness.file_modified_at),
                            written: formatRelative(selected.created_at),
                          })}`
                        : ""}
                    </Alert>
                  )}

                  {selected.inbound && selected.inbound.findings?.length > 0 && (
                    <Box>
                      <Typography variant="caption" sx={{ color: "text.secondary" }}>
                        {t("settingsAccess.fixes.inboundFound")}
                        {selected.inbound.verdict === "block"
                          ? ` ${t("settingsAccess.fixes.inboundBlocked")}`
                          : ""}
                      </Typography>
                      <FindingList findings={selected.inbound.findings} />
                    </Box>
                  )}

                  <Box>
                    <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("settingsAccess.fixes.whatBroke")}</Typography>
                    <Typography variant="body2" sx={{ whiteSpace: "pre-wrap" }}>
                      {selected.fix_description || t("settingsAccess.fixes.noDescription")}
                    </Typography>
                  </Box>

                  <Box>
                    <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("settingsAccess.fixes.proposedDiff")}</Typography>
                    <Box sx={{
                      border: 1, borderColor: "divider", borderRadius: 1, overflow: "hidden",
                      maxHeight: 340,
                    }}>
                      <CodeHighlighter
                        language="diff"
                        customStyle={{ margin: 0, fontSize: "0.75rem", maxHeight: 340 }}
                        wrapLongLines
                      >
                        {selected.proposed_diff || t("settingsAccess.fixes.diffUnavailable")}
                      </CodeHighlighter>
                    </Box>
                  </Box>

                  {selected.reviewed_by && (
                    <Box>
                      <Typography variant="caption" sx={{ color: "text.secondary" }}>
                        {t("settingsAccess.fixes.reviewedBy", { name: selected.reviewed_by })}
                        {selected.reviewed_at ? ` • ${formatRelative(selected.reviewed_at)}` : ""}
                      </Typography>
                      {selected.review_notes && (
                        <Typography variant="body2" sx={{ whiteSpace: "pre-wrap", mt: 0.5 }}>
                          {selected.review_notes}
                        </Typography>
                      )}
                    </Box>
                  )}

                  {selected.applied_at && (
                    <Alert severity="success" variant="outlined">
                      {t("settingsAccess.fixes.applied", { when: formatRelative(selected.applied_at) })}
                    </Alert>
                  )}
                </Stack>
              )}
            </Box>
          </Box>
        )}
      </DialogContent>

      <DialogActions sx={{ justifyContent: "space-between", px: 2 }}>
        <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
          <Typography variant="caption" sx={{ color: "text.secondary" }}>
            {selected ? t("settingsAccess.fixes.selectedFix", { id: selected.id }) : t("settingsAccess.fixes.noneSelected")}
          </Typography>
          {rejectAllCount > 0 && (
            <Button
              size="small"
              color="error"
              startIcon={<CancelIcon />}
              disabled={actionBusy}
              onClick={() => setConfirmBulk("rejectAll")}
            >
              {t("settingsAccess.fixes.rejectAll", { count: rejectAllCount })}
            </Button>
          )}
          {outOfDateCount > 0 && outOfDateCount < rejectAllCount && (
            <Button
              size="small"
              color="error"
              disabled={actionBusy}
              onClick={() => setConfirmBulk("rejectOutOfDate")}
            >
              {t("settingsAccess.fixes.rejectOutOfDate", { count: outOfDateCount })}
            </Button>
          )}
          {approvableFixes.length > 1 && (
            <Button
              size="small"
              color="primary"
              startIcon={<DoneAllIcon />}
              disabled={actionBusy}
              onClick={() => runAction("approve", approvableFixes)}
            >
              {t("settingsAccess.fixes.approveAll", { count: approvableFixes.length })}
            </Button>
          )}
          {approvedFixes.length > 1 && (
            <Tooltip title={heldBackCount ? t(applicableFixes.length ? "settingsAccess.fixes.applySkips" : "settingsAccess.fixes.applyNoneFit", { count: heldBackCount }) : ""}>
              <span>
                <Button
                  size="small"
                  color="success"
                  startIcon={<PlayIcon />}
                  disabled={actionBusy || applicableFixes.length === 0}
                  onClick={() => setConfirmApply(applicableFixes)}
                >
                  {t("settingsAccess.fixes.applyAllCount", { count: applicableFixes.length })}
                </Button>
              </span>
            </Tooltip>
          )}
          {finishedCount > 0 && (
            <Tooltip title={t("settingsAccess.fixes.clearAllTooltip")}>
              <span>
                <Button
                  size="small"
                  startIcon={<ClearAllIcon />}
                  disabled={actionBusy}
                  onClick={() => setConfirmBulk("clear")}
                >
                  {t("settingsAccess.fixes.clearAll", { count: finishedCount })}
                </Button>
              </span>
            </Tooltip>
          )}
        </Stack>
        <Stack direction="row" spacing={1}>
          {selected && selected.status === "approved" && (
            <Button
              size="small"
              color="error"
              startIcon={<CancelIcon />}
              disabled={actionBusy}
              onClick={() => handleReject(selected)}
            >
              {t("settingsAccess.fixes.reject")}
            </Button>
          )}
          {selected && (selected.status === "proposed" || selected.status === "triaged") && (
            <>
              <Button
                size="small"
                color="error"
                startIcon={<CancelIcon />}
                disabled={actionBusy}
                onClick={() => handleReject(selected)}
              >
                {t("settingsAccess.fixes.reject")}
              </Button>
              {!failedChecks(selected) && (
                <Button
                  size="small"
                  variant="contained"
                  color="primary"
                  startIcon={<CheckCircleIcon />}
                  disabled={actionBusy}
                  onClick={() => handleApprove(selected)}
                >
                  {t("settingsAccess.fixes.approve")}
                </Button>
              )}
            </>
          )}
          {selected && selected.status === "approved" && !failedChecks(selected) && (
            <Button
              size="small"
              variant="contained"
              color="success"
              startIcon={<PlayIcon />}
              disabled={actionBusy || selectedFreshness === "out_of_date" || selectedFreshness === "manual"}
              onClick={() => handleApply(selected)}
            >
              {selectedFreshness === "out_of_date" || selectedFreshness === "manual"
                ? t("settingsAccess.fixes.cannotApply")
                : t("settingsAccess.fixes.applyToFilesystem")}
            </Button>
          )}
          <Button size="small" onClick={onClose}>{t("settingsAccess.fixes.close")}</Button>
        </Stack>
      </DialogActions>
      <ConfirmActionDialog
        open={confirmApply !== null}
        onClose={() => setConfirmApply(null)}
        onConfirm={() => {
          const targets = confirmApply;
          setConfirmApply(null);
          runAction("apply", targets);
        }}
        title={applyingChangedFile
          ? t("settingsAccess.fixes.applyChangedTitle")
          : confirmApply && confirmApply.length > 1 ? t("settingsAccess.fixes.applyManyTitle", { count: confirmApply.length }) : t("settingsAccess.fixes.applyOneTitle")}
        description={t("settingsAccess.fixes.applyDescription")}
        extra={applyingChangedFile ? (
          <Alert severity="warning" variant="outlined">{t("settingsAccess.fixes.applyChangedWarning")}</Alert>
        ) : confirmApply && confirmApply.length > 1 && heldBackCount > 0 ? (
          <Alert severity="info" variant="outlined">{t("settingsAccess.fixes.applySkips", { count: heldBackCount })}</Alert>
        ) : null}
        facts={(confirmApply || []).slice(0, 8).map((f) => ({ label: `#${f.id}`, value: f.file_path || "" }))}
        keeps={t("settingsAccess.fixes.applyKeeps")}
        reversible
        confirmLabel={confirmApply && confirmApply.length > 1 ? t("settingsAccess.fixes.applyAll") : t("settingsAccess.fixes.apply")}
      />
      <ConfirmActionDialog
        open={confirmBulk === "rejectAll" || confirmBulk === "rejectOutOfDate"}
        onClose={() => setConfirmBulk(null)}
        onConfirm={() => runBulk(confirmBulk)}
        title={confirmBulk === "rejectOutOfDate"
          ? t("settingsAccess.fixes.rejectOutOfDateTitle", { count: outOfDateCount })
          : t("settingsAccess.fixes.rejectAllTitle", { count: rejectAllCount })}
        description={confirmBulk === "rejectOutOfDate"
          ? t("settingsAccess.fixes.rejectOutOfDateDescription")
          : t("settingsAccess.fixes.rejectAllDescription")}
        extra={confirmBulk === "rejectOutOfDate"
          ? notShownNote(outOfDateCount, outOfDateFixes.length)
          : notShownNote(rejectAllCount, waitingFixes.length)}
        facts={(confirmBulk === "rejectOutOfDate" ? outOfDateFixes : waitingFixes)
          .slice(0, 8).map((f) => ({ label: `#${f.id}`, value: f.file_path || "" }))}
        keeps={t("settingsAccess.fixes.rejectAllKeeps")}
        confirmLabel={t("settingsAccess.fixes.rejectAllConfirm")}
      />
      <ConfirmActionDialog
        open={confirmBulk === "clear"}
        onClose={() => setConfirmBulk(null)}
        onConfirm={() => runBulk("clear")}
        title={t("settingsAccess.fixes.clearTitle", { count: finishedCount })}
        description={t("settingsAccess.fixes.clearDescription")}
        extra={notShownNote(finishedCount, finishedFixes.length)}
        keeps={t("settingsAccess.fixes.clearKeeps")}
        confirmLabel={t("settingsAccess.fixes.clearConfirm")}
      />
    </Dialog>
  );
}
