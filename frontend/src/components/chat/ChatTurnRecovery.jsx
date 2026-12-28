// frontend/src/components/chat/ChatTurnRecovery.jsx
// A turn the chat model could not take (chat:error with a code): what is
// missing, and the button that gets it and then answers the message that was
// sent. Shared by the Chat page and the floating chat.

import React, { useEffect, useRef, useState } from "react";
import { Alert, Box, Button, CircularProgress, LinearProgress, Typography } from "@mui/material";
import { useUiTranslation } from "../../i18n";
import { startPluginsForRoute } from "../../hooks/useGpuIntent";
import { useDownloadStatus, useModelDownloadsStore } from "../../stores/useModelDownloadsStore";
import { chatErrorMessage } from "../../utils/chatAttachment";
import { displayNeedOf } from "../../api/agentDisplayService";
import AgentDisplayInstall from "../agent/AgentDisplayInstall";

const CHAT_ROUTE = "/chat";
// vision_model_missing: a picture was sent and no installed model reads
// pictures. display_packages_missing: a screen task, and the agent display's
// packages are not installed.
const MODEL_CODES = ["model_missing", "vision_model_missing"];
const CODES = [...MODEL_CODES, "ollama_down", "display_packages_missing"];

/** The recovery a chat:error payload offers, or null for an ordinary error. */
export function chatRecoveryOf(payload) {
  if (!payload || !CODES.includes(payload.code)) return null;
  if (MODEL_CODES.includes(payload.code) && !payload.model) return null;
  return {
    code: payload.code,
    display: displayNeedOf(payload),
    model: payload.model || null,
    reason: payload.reason || "",
    external: payload.external === true,
    text: chatErrorMessage(payload),
  };
}

/**
 * recovery: from chatRecoveryOf. onResend: send the same message again (the
 * surface owns how). onDismiss: the person closed the notice.
 */
export default function ChatTurnRecovery({ recovery, onResend, onDismiss, dense = false }) {
  const { t } = useUiTranslation();
  const [working, setWorking] = useState(false);
  const [problem, setProblem] = useState(null);
  const pull = useDownloadStatus("ollama", null);
  const refusal = useModelDownloadsStore((s) => s.refusals.ollama);
  const version = useModelDownloadsStore((s) => s.versions.ollama);
  // The downloader's status is its last pull's until it starts this one, so a
  // failure counts only after this pull was seen running; a start it refused
  // (Network Access off, another pull) is counted from the press.
  const seen = useRef(null);
  const resendRef = useRef(onResend);
  useEffect(() => {
    resendRef.current = onResend;
  });

  const { code, model, external } = recovery;
  const installsModel = MODEL_CODES.includes(code);

  const install = () => {
    const store = useModelDownloadsStore.getState();
    seen.current = { running: false, refusals: store.refusals.ollama?.n || 0, version: store.versions.ollama };
    setProblem(null);
    setWorking(true);
    store.installAll("ollama", [{ body: { model }, name: model, status: { current_model: model, progress: 0 } }]);
  };

  useEffect(() => {
    if (!working || !installsModel || !seen.current) return;
    if ((refusal?.n || 0) > seen.current.refusals) {
      setWorking(false);
      setProblem(refusal.message || t("chat.recovery.noReason"));
      return;
    }
    if (pull?.is_downloading) {
      seen.current.running = true;
      return;
    }
    if (version === seen.current.version) return;
    // The pull ended, or the model turned out to be installed already.
    setWorking(false);
    if (seen.current.running && pull?.status === "failed") {
      setProblem(pull.error || t("chat.recovery.noReason"));
      return;
    }
    resendRef.current?.();
  }, [working, installsModel, pull, refusal, version, t]);

  const start = async () => {
    setProblem(null);
    setWorking(true);
    let failed = null;
    try {
      const res = await startPluginsForRoute(CHAT_ROUTE);
      if (!res?.success) failed = res?.error || t("chat.recovery.noReason");
    } catch (err) {
      failed = err?.message || t("chat.recovery.noReason");
    }
    setWorking(false);
    if (failed) setProblem(failed);
    else resendRef.current?.();
  };

  if (recovery.display) {
    return (
      <AgentDisplayInstall
        need={recovery.display}
        onInstalled={() => resendRef.current?.()}
        onDismiss={onDismiss}
        dense={dense}
        sx={{ mb: 1, ...(dense ? { mx: 1 } : {}) }}
      />
    );
  }

  let text;
  let label;
  let press;
  if (installsModel) {
    const missing = code === "vision_model_missing" ? "chat.recovery.visionMissing" : "chat.recovery.modelMissing";
    text = working ? t("chat.recovery.installing", { model }) : t(missing, { model });
    label = t("chat.recovery.install", { model });
    press = install;
    if (problem) text = t("chat.recovery.installFailed", { model, error: problem });
  } else if (external) {
    text = recovery.text;
    label = t("chat.recovery.sendAgain");
    press = () => resendRef.current?.();
  } else {
    text = working ? t("chat.recovery.starting") : t("chat.recovery.ollamaDown");
    label = t("chat.recovery.start");
    press = start;
    if (problem) text = t("chat.recovery.startFailed", { error: problem });
    else if (!working && recovery.reason) text = t("chat.recovery.startFailed", { error: recovery.reason });
  }

  const pulling = working && installsModel;
  const percent = pulling && pull?.is_downloading ? Number(pull.progress) || 0 : 0;

  return (
    <Alert
      severity={problem ? "error" : working ? "info" : "warning"}
      sx={{ mb: 1, py: 0, ...(dense ? { mx: 1, fontSize: "0.75rem" } : {}) }}
      onClose={working ? undefined : onDismiss}
      action={
        <Button
          color="inherit"
          size="small"
          disabled={working}
          startIcon={working ? <CircularProgress size={14} color="inherit" /> : null}
          onClick={press}
          sx={{ whiteSpace: "nowrap" }}
        >
          {label}
        </Button>
      }
    >
      <Typography variant="body2" sx={dense ? { fontSize: "0.75rem" } : undefined}>
        {text}
      </Typography>
      {pulling && (
        <Box sx={{ mt: 0.5, minWidth: 160 }}>
          <LinearProgress variant={percent > 0 ? "determinate" : "indeterminate"} value={percent} />
          {percent > 0 && (
            <Typography variant="caption">{t("chat.recovery.progress", { progress: Math.round(percent) })}</Typography>
          )}
        </Box>
      )}
    </Alert>
  );
}
