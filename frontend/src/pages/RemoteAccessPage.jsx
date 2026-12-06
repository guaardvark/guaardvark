// frontend/src/pages/RemoteAccessPage.jsx
import React, { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Box, Button, CircularProgress, Stack, Typography } from "@mui/material";
import PageLayout from "../components/layout/PageLayout";
import { getRemoteAccessStatus, turnRemoteAccessOn } from "../api/remoteAccess";
import { useUiTranslation } from "../i18n";

const K = "remoteAccess.page";
const E = "remoteAccess.errors";

/**
 * Pairing and the Tailscale steps are served by the Remote Access service on
 * 127.0.0.1, so they exist only in a browser on the machine itself. The backend
 * decides whether this browser is one and only then names the address to embed.
 */
const RemoteAccessPage = () => {
  const { t } = useUiTranslation();
  const [status, setStatus] = useState(null);
  const [failure, setFailure] = useState(null);
  // Why Turn on did not work. Kept until the next try: a status read that succeeds says nothing about it.
  const [startError, setStartError] = useState(null);
  const [starting, setStarting] = useState(false);
  const alive = useRef(true);

  const load = useCallback(async () => {
    const r = await getRemoteAccessStatus();
    if (!alive.current) return;
    setFailure(r.status ? null : r.failure || t(`${E}.noAnswer`));
    if (r.status) setStatus(r.status);
  }, [t]);

  useEffect(() => {
    alive.current = true;
    load();
    return () => {
      alive.current = false;
    };
  }, [load]);

  const start = async () => {
    setStarting(true);
    setStartError(null);
    try {
      const r = await turnRemoteAccessOn(() => alive.current);
      if (!alive.current) return;
      if (r.status) setStatus(r.status);
      if (r.timedOut) setStartError(t(`${E}.startTimedOut`));
    } catch (e) {
      if (!alive.current) return;
      setStartError(e?.message || t(`${E}.startRefused`));
      load();
    } finally {
      if (alive.current) setStarting(false);
    }
  };

  let body = <CircularProgress size={24} />;
  if (failure && !status) {
    body = (
      <Alert severity="warning" action={<Button color="inherit" size="small" onClick={load}>{t(`${K}.tryAgain`)}</Button>}>
        {failure}
      </Alert>
    );
  } else if (status && !status.at_machine) {
    body = (
      <Alert severity="info">
        {status.machine ? t(`${K}.notAtMachine`, { machine: status.machine }) : t(`${K}.notAtMachineUnnamed`)}
      </Alert>
    );
  } else if (status && !status.running) {
    body = (
      <Stack spacing={2} alignItems="flex-start">
        <Typography variant="body1">{t(`${K}.off`)}</Typography>
        {startError && <Alert severity="error">{t(`${E}.didNotTurnOn`, { reason: startError })}</Alert>}
        {failure && <Alert severity="warning">{failure}</Alert>}
        <Button
          variant="contained"
          onClick={start}
          disabled={starting}
          startIcon={starting ? <CircularProgress size={16} color="inherit" /> : null}
          data-testid="remote-access-turn-on"
        >
          {starting ? t(`${K}.turningOn`) : startError ? t(`${K}.tryAgain`) : t(`${K}.turnOn`)}
        </Button>
      </Stack>
    );
  } else if (status) {
    body = (
      <Box
        component="iframe"
        title={t(`${K}.frameTitle`)}
        src={status.page_url}
        data-testid="remote-access-frame"
        sx={{ width: "100%", height: "calc(100vh - 160px)", border: 0, borderRadius: 1 }}
      />
    );
  }

  return <PageLayout title={t("remoteAccess.title")}>{body}</PageLayout>;
};

export default RemoteAccessPage;
