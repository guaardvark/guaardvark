// What the posting queue is doing with one approved outreach draft: why it is
// held (a posting limit, a switch, a guard), that it is posting now, or how
// its last try ended. "Post now" sends it ahead of the queue.
import React, { useState } from "react";
import { Alert, Button, Stack, Typography } from "@mui/material";
import { postNow } from "../../api/outreachService";
import { usePendingApprovals } from "../../hooks/usePendingApprovals";
import { useAppStore } from "../../stores/useAppStore";
import { useUiTranslation } from "../../i18n";

const QueuedDraftState = ({ draft, disabled, onInfo, onError }) => {
  const { t } = useUiTranslation();
  const { watched, refreshWatched } = usePendingApprovals();
  const setAgentScreenOpen = useAppStore((s) => s.setAgentScreenOpen);
  const [starting, setStarting] = useState(false);

  const running = watched?.running;
  const runningThis = running?.event_id === draft.id;
  const last = watched?.last?.event_id === draft.id ? watched.last : null;
  const byApi = (watched?.api_platforms || []).includes((draft.platform || "").toLowerCase());
  const inQueue = (watched?.waiting || []).find((row) => row.id === draft.id);
  const holdReason = inQueue?.post_wait || inQueue?.post_refusal;

  const start = async () => {
    setStarting(true);
    try {
      const out = await postNow(draft.id);
      onInfo?.(out?.message || t("approvals.outreach.postingInQueue"));
      await refreshWatched();
    } catch (err) {
      onError?.(err.message);
    } finally {
      setStarting(false);
    }
  };

  return (
    <Stack spacing={1}>
      {holdReason && !runningThis && (
        <Alert severity="warning" sx={{ py: 0.25 }}>{t("approvals.outreach.queueHeld", { reason: holdReason })}</Alert>
      )}
      {runningThis && (
        <Alert
          severity="info"
          sx={{ py: 0.25 }}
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
        <Alert severity={last.posted ? "success" : "warning"} sx={{ py: 0.25 }}>{last.message}</Alert>
      )}
      <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
        <Button size="small" variant="outlined" disabled={disabled || starting || Boolean(running)} onClick={start}>
          {starting ? t("approvals.outreach.starting") : t("approvals.outreach.postNowApi")}
        </Button>
        {running && !runningThis && (
          <Typography variant="caption" sx={{ color: "text.secondary" }}>
            {t("approvals.outreach.otherPosting", { id: running.event_id })}
          </Typography>
        )}
      </Stack>
    </Stack>
  );
};

export default QueuedDraftState;
