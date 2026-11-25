/**
 * AgentUndoNotice - under a tool card whose call wrote over, moved or deleted
 * files: which files, and Undo. A file that changed since asks before it is
 * overwritten.
 */
import React, { useEffect, useState } from "react";
import PropTypes from "prop-types";
import { Alert, Box, Typography } from "@mui/material";
import { ActionButton } from "../settings/ui";
import { getAgentUndo, undoAgentAction } from "../../api/agentUndoService";
import { useUiTranslation } from "../../i18n";

const AgentUndoNotice = ({ undo }) => {
  const { t } = useUiTranslation();
  // kept | undone | expired | not_kept
  const [status, setStatus] = useState(undo?.undoable ? "kept" : "not_kept");
  const [busy, setBusy] = useState(false);
  const [conflicts, setConflicts] = useState(null);
  const [error, setError] = useState("");
  const id = undo?.id;
  const undoable = Boolean(undo?.undoable);

  // A card restored from history may show an action that was undone since, or
  // one the holding folder no longer keeps.
  useEffect(() => {
    if (!id || !undoable) return undefined;
    let live = true;
    getAgentUndo(id)
      .then((res) => {
        if (live && res?.action?.status) setStatus(res.action.status);
      })
      .catch((e) => {
        if (live && e?.status === 404) setStatus("expired");
      });
    return () => {
      live = false;
    };
  }, [id, undoable]);

  if (!id) return null;
  const files = (undo.files || []).join(", ");

  const run = async (force = false) => {
    setBusy(true);
    setError("");
    try {
      await undoAgentAction(id, { force });
      setStatus("undone");
      setConflicts(null);
    } catch (e) {
      if (e.status === 409 && e.data?.conflicts) setConflicts(e.data.conflicts);
      else if (e.status === 404) setStatus("expired");
      else setError(e.message || String(e));
    } finally {
      setBusy(false);
    }
  };

  const line = {
    kept: t("chat.agentUndo.kept", { files }),
    undone: t("chat.agentUndo.undone", { files }),
    expired: t("chat.agentUndo.expired", { files }),
    not_kept: t("chat.agentUndo.notKept", { files, reason: undo.reason || "" }),
  }[status] || files;

  return (
    <Box data-testid="agent-undo-notice" sx={{ mt: 0.75, p: 1, borderRadius: 1, border: 1, borderColor: "divider" }}>
      <Typography variant="caption" sx={{ display: "block", wordBreak: "break-word" }}>{line}</Typography>
      {conflicts && (
        <Alert severity="warning" sx={{ mt: 0.5, py: 0 }}>
          {t("chat.agentUndo.conflicts", {
            files: conflicts.map((c) => `${c.path} (${c.reason})`).join("; "),
          })}
        </Alert>
      )}
      {error && <Typography variant="caption" sx={{ color: "error.main", display: "block" }}>{error}</Typography>}
      {status === "kept" && (
        <Box sx={{ mt: 0.5, display: "flex", gap: 1 }}>
          <ActionButton kind="neutral" loading={busy} onClick={() => run(Boolean(conflicts))}>
            {conflicts ? t("chat.agentUndo.undoAnyway") : t("chat.agentUndo.undo")}
          </ActionButton>
          {conflicts && (
            <ActionButton kind="link" onClick={() => setConflicts(null)}>
              {t("chat.agentUndo.keep")}
            </ActionButton>
          )}
        </Box>
      )}
    </Box>
  );
};

AgentUndoNotice.propTypes = {
  undo: PropTypes.shape({
    id: PropTypes.string,
    files: PropTypes.arrayOf(PropTypes.string),
    undoable: PropTypes.bool,
    reason: PropTypes.string,
  }),
};

export default AgentUndoNotice;
