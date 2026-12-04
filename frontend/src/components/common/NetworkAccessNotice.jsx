// frontend/src/components/common/NetworkAccessNotice.jsx
// The way through a Network Access refusal (api/networkAccess.js): the
// server's sentence and a "Turn on Network Access" button that sets the mode
// to the one the refusal needs, then repeats the action when the page gave a
// way to.
//
// NetworkAccessNotice is mounted once in App and answers every refusal
// announced on NETWORK_ACCESS_BLOCKED_EVENT, so pages that only log their
// errors still offer the button. A refusal is shown once until Network Access
// changes, unless a page asks for it again (offerNetworkAccess).
// NetworkAccessAlert is the same thing inline, for a page that shows the
// refusal where the action was; while one is on screen the notice stays quiet
// about refusals no page asked it to show.
/* eslint-env browser */

import React, { useCallback, useEffect, useRef, useState } from "react";
import PropTypes from "prop-types";
import { Alert, Box, Button, CircularProgress, IconButton, Snackbar } from "@mui/material";
import CloseIcon from "@mui/icons-material/Close";
import { useNavigate } from "react-router-dom";

import {
  blockKey,
  DEVICE_REFUSED_CODE,
  NETWORK_ACCESS_BLOCKED_EVENT,
  NETWORK_ACCESS_SETTINGS_PATH,
  notifyNetworkAccessChanged,
  onNetworkAccessChanged,
} from "../../api/networkAccess";
import { updateNetworkAccess } from "../../api/settingsService";
import { translate, useUiTranslation } from "../../i18n";

const K = "layoutCommon.networkAccess";

// How many NetworkAccessAlerts are on screen.
let inlineAlerts = 0;
const INLINE_GRACE_MS = 400;

/** "Off", "Local network" or "Internet" in the interface's language. */
export const networkAccessModeName = (mode) => translate(`${K}.modes.${mode}`, { defaultValue: mode || "" });

/** The sentence to show for a refusal: the server's, or a plain fallback. */
export const blockMessage = (block) =>
  block?.message || translate(`${K}.blocked`, { mode: networkAccessModeName(block?.needed || "internet") });

/**
 * What to say when the change itself was refused. Another device without the
 * API key may not change Network Access (403); anything else says why.
 */
export function describeChangeFailure(error) {
  if (error?.status === 401 || error?.status === 403) {
    return translate(`${K}.changeElsewhere`, {
      machine: error.data?.machine || translate("messages.access.defaultMachine"),
    });
  }
  const reason = typeof error?.message === "string" ? error.message.trim() : "";
  return reason ? translate(`${K}.failedWithError`, { error: reason }) : translate(`${K}.failed`);
}

/**
 * turnOn(block, retry): sets Network Access to block.needed, tells the page,
 * then runs retry (its own errors are the page's to show). State: busy, the
 * mode set (`done`), whether retry ran, and the failure sentence (`error`).
 */
export function useTurnOnNetworkAccess() {
  const [state, setState] = useState({ busy: false, done: null, retried: false, error: null });
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const turnOn = useCallback(async (block, retry) => {
    if (!block) return false;
    setState({ busy: true, done: null, retried: false, error: null });
    let snapshot;
    try {
      snapshot = await updateNetworkAccess({ mode: block.needed });
    } catch (error) {
      if (alive.current) setState({ busy: false, done: null, retried: false, error: describeChangeFailure(error) });
      return false;
    }
    notifyNetworkAccessChanged(snapshot);
    const mode = snapshot?.mode || block.needed;
    if (alive.current) setState({ busy: Boolean(retry), done: mode, retried: Boolean(retry), error: null });
    if (retry) {
      try {
        await retry();
      } catch (error) {
        console.warn("NetworkAccessNotice: the repeated action failed:", error);
      }
      if (alive.current) setState((s) => ({ ...s, busy: false }));
    }
    return true;
  }, []);

  const reset = useCallback(() => setState({ busy: false, done: null, retried: false, error: null }), []);
  return { ...state, turnOn, reset };
}

function doneText(done, retried) {
  const mode = networkAccessModeName(done);
  return retried ? translate(`${K}.doneRetried`, { mode }) : translate(`${K}.done`, { mode });
}

/** Inline: the refusal, the button, and what happened. */
export function NetworkAccessAlert({ block, retry, onDone, severity = "warning", sx }) {
  const { t } = useUiTranslation();
  const { busy, done, retried, error, turnOn } = useTurnOnNetworkAccess();
  useEffect(() => {
    inlineAlerts += 1;
    return () => {
      inlineAlerts -= 1;
    };
  }, []);

  if (!block) return null;
  const deviceRefused = block.code === DEVICE_REFUSED_CODE;
  const press = async () => {
    if (await turnOn(block, retry)) onDone?.();
  };

  return (
    <Alert
      severity={done ? "success" : error ? "error" : severity}
      sx={sx}
      data-testid="network-access-alert"
      action={
        !done && !deviceRefused ? (
          <Button
            color="inherit"
            size="small"
            onClick={press}
            disabled={busy}
            startIcon={busy ? <CircularProgress size={14} color="inherit" /> : null}
            sx={{ whiteSpace: "nowrap" }}
            data-testid="network-access-turn-on"
          >
            {t(`${K}.turnOn`)}
          </Button>
        ) : null
      }
    >
      {done ? doneText(done, retried) : blockMessage(block)}
      {error && (
        <Box component="span" sx={{ display: "block", mt: 0.5 }}>
          {error}
        </Box>
      )}
    </Alert>
  );
}

NetworkAccessAlert.propTypes = {
  // From networkAccessBlockOf (api/networkAccess.js).
  block: PropTypes.shape({
    code: PropTypes.string,
    message: PropTypes.string,
    needed: PropTypes.oneOf(["local", "internet"]),
  }),
  // Repeats the refused action once Network Access is on.
  retry: PropTypes.func,
  // Called after Network Access was turned on (and retry ran).
  onDone: PropTypes.func,
  severity: PropTypes.string,
  sx: PropTypes.object,
};

export default function NetworkAccessNotice() {
  const { t } = useUiTranslation();
  const navigate = useNavigate();
  // { block, retry }
  const [notice, setNotice] = useState(null);
  const shown = useRef(new Set());
  const { busy, done, retried, error, turnOn, reset } = useTurnOnNetworkAccess();
  const busyRef = useRef(false);
  busyRef.current = busy;

  useEffect(() => {
    const timers = new Set();
    // Waiting announcements, by key; an offer for the same refusal replaces one.
    const waiting = new Map();
    const show = (detail) => {
      if (busyRef.current) return;
      reset();
      setNotice({ block: detail.block, retry: detail.retry });
    };
    const onBlocked = (event) => {
      const detail = event.detail;
      if (!detail?.block) return;
      const key = blockKey(detail.block);
      if (detail.offered) {
        const timer = waiting.get(key);
        if (timer) {
          window.clearTimeout(timer);
          timers.delete(timer);
          waiting.delete(key);
        }
        shown.current.add(key);
        show(detail);
        return;
      }
      if (shown.current.has(key) || waiting.has(key)) return;
      const timer = window.setTimeout(() => {
        timers.delete(timer);
        waiting.delete(key);
        if (shown.current.has(key) || inlineAlerts > 0) return;
        shown.current.add(key);
        show(detail);
      }, INLINE_GRACE_MS);
      timers.add(timer);
      waiting.set(key, timer);
    };
    window.addEventListener(NETWORK_ACCESS_BLOCKED_EVENT, onBlocked);
    // A new mode: refusals seen before may be shown again.
    const stopWatching = onNetworkAccessChanged(() => shown.current.clear());
    return () => {
      timers.forEach((timer) => window.clearTimeout(timer));
      window.removeEventListener(NETWORK_ACCESS_BLOCKED_EVENT, onBlocked);
      stopWatching();
    };
  }, [reset]);

  const close = (_event, reason) => {
    if (reason === "clickaway" || busy) return;
    setNotice(null);
  };

  const block = notice?.block;
  const deviceRefused = block?.code === DEVICE_REFUSED_CODE;

  return (
    <Snackbar
      open={Boolean(notice)}
      onClose={close}
      autoHideDuration={done && !busy ? 8000 : null}
      anchorOrigin={{ vertical: "top", horizontal: "center" }}
    >
      <Alert
        severity={done ? "success" : error ? "error" : "warning"}
        variant="filled"
        sx={{ maxWidth: 560, "& .MuiAlert-message": { flex: 1 } }}
        data-testid="network-access-notice"
        action={
          <IconButton
            color="inherit"
            size="small"
            aria-label={t("common.close")}
            disabled={busy}
            onClick={() => setNotice(null)}
          >
            <CloseIcon fontSize="small" />
          </IconButton>
        }
      >
        {block && (done ? doneText(done, retried) : blockMessage(block))}
        {error && (
          <Box component="span" sx={{ display: "block", mt: 0.5 }}>
            {error}
          </Box>
        )}
        {/* Under the sentence, so the sentence keeps the full width. */}
        {!deviceRefused && (
          <Box sx={{ display: "flex", flexWrap: "wrap", gap: 1, mt: 1 }}>
            {!done && (
              <Button
                color="inherit"
                size="small"
                variant="outlined"
                disabled={busy}
                startIcon={busy ? <CircularProgress size={14} color="inherit" /> : null}
                sx={{ whiteSpace: "nowrap" }}
                onClick={() => turnOn(block, notice?.retry)}
                data-testid="network-access-turn-on"
              >
                {t(`${K}.turnOn`)}
              </Button>
            )}
            <Button
              color="inherit"
              size="small"
              sx={{ whiteSpace: "nowrap" }}
              disabled={busy}
              onClick={() => {
                setNotice(null);
                navigate(NETWORK_ACCESS_SETTINGS_PATH);
              }}
            >
              {t(`${K}.settingsLink`)}
            </Button>
          </Box>
        )}
      </Alert>
    </Snackbar>
  );
}
