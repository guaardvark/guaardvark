// frontend/src/components/settings/UpdatesPanel.jsx
import React, { useCallback, useEffect, useRef, useState } from "react";
import { Box, LinearProgress, Typography } from "@mui/material";
import { applyUpdate, checkForUpdates, getUpdateStatus, getWhatsNew } from "../../api/updateService";
import { NETWORK_ACCESS_OFF_CODE, networkAccessBlockOf } from "../../api/networkAccess";
import { getNetworkAccess } from "../../api/settingsService";
import { NetworkAccessAlert } from "../common/NetworkAccessNotice";
import WhatsNewDialog from "./WhatsNewDialog";
import { ActionButton, Cluster, ConfirmActionDialog, Hint, Line, SettingsPanel, StatusPill } from "./ui";
import { useUiTranslation } from "../../i18n";

const POLL_MS = 2000;
const IN_FLIGHT = ["checking", "applying"];
const K = "settingsSections.updates";

const statusOf = (result) => result?.data ?? null;
// The update service's own refusal when the check may not reach GitHub.
const WEB_ACCESS_OFF = "web_access_off";

/**
 * Settings → Updates (backend/services/update_service.py). Nothing is asked
 * of GitHub until Check for updates is pressed. The backend offers a release
 * only after verifying its signature, and Update now installs that one.
 * "What's new" shows the changelog section the backend read from that
 * verified release, or from the installed files for the running version.
 */
// Hundreds of paths would bury the rest of the panel; data/updater/journal.json has them all.
const shortList = (files, shown = 8) =>
  files.slice(0, shown).join(", ") + (files.length > shown ? ` … (+${files.length - shown})` : "");

const UpdatesPanel = ({ showMessage }) => {
  const { t } = useUiTranslation();
  const [status, setStatus] = useState(null);
  const [refusal, setRefusal] = useState(null);
  // A Network Access refusal, shown with the button that turns it on.
  const [blocked, setBlocked] = useState(null);
  const [pending, setPending] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  // { notes, installed } while the What's new dialog is open.
  const [whatsNew, setWhatsNew] = useState(null);
  // During the restart the backend does not answer; the last status stays up.
  const [unreachable, setUnreachable] = useState(false);
  const alive = useRef(true);

  const refresh = useCallback(async () => {
    const result = await getUpdateStatus();
    if (!alive.current) return null;
    const next = statusOf(result);
    setUnreachable(!next);
    if (next) setStatus(next);
    return next;
  }, []);

  useEffect(() => {
    alive.current = true;
    refresh();
    return () => {
      alive.current = false;
    };
  }, [refresh]);

  const phase = status?.phase || "idle";
  const inFlight = IN_FLIGHT.includes(phase);

  useEffect(() => {
    if (!inFlight) return undefined;
    const timer = setInterval(refresh, POLL_MS);
    return () => clearInterval(timer);
  }, [inFlight, refresh]);

  // The refusal as a Network Access block when the mode is what stands in the
  // way, so the panel can offer to change it; otherwise null.
  const blockOf = async (result) => {
    const block = networkAccessBlockOf(result);
    if (block) return block;
    if (result?.refusal?.code !== WEB_ACCESS_OFF) return null;
    try {
      const snapshot = await getNetworkAccess();
      if (snapshot?.mode === "internet") return null;
    } catch {
      return null;
    }
    return { code: NETWORK_ACCESS_OFF_CODE, message: refusalText(result.refusal), needed: "internet" };
  };

  const run = async (action) => {
    setPending(true);
    setRefusal(null);
    setBlocked(null);
    const result = await action();
    if (!alive.current) return;
    const block = await blockOf(result);
    if (!alive.current) return;
    setPending(false);
    const next = statusOf(result);
    if (next) setStatus(next);
    if (block) setBlocked({ block, action });
    else if (result?.refusal) setRefusal(result.refusal);
    else if (result?.error) showMessage?.(result.error, "error");
  };

  const showInstalledNotes = async () => {
    const result = await getWhatsNew();
    if (!alive.current) return;
    setWhatsNew({
      notes: result?.data || { version: status?.installed_version, markdown: "" },
      installed: true,
    });
  };

  const refusalText = (r) =>
    t(`${K}.refusals.${r.code}`, {
      defaultValue: r.message,
      host: r.host,
      reason: r.reason ? ` (${r.reason})` : "",
      command: r.command,
      master: r.master,
      count: r.commits,
      running: (r.running || []).join("; "),
    });

  const shown = refusal || status?.refusal;
  const candidate = status?.candidate;
  const apply = status?.apply;
  const container = status?.install_kind === "container";
  const canCheck = status && !container && status.install_kind === "checkout" && status.set_up;

  return (
    <SettingsPanel id="settings-updates" title={t(`${K}.title`)}>
      <Cluster label={t(`${K}.label`)} help={t(`${K}.help`)}>
        <Line>
          <StatusPill
            tone="neutral"
            label={
              status?.installed_version
                ? t(`${K}.installed`, { version: status.installed_version })
                : t(`${K}.loading`)
            }
          />
          {canCheck && (
            <ActionButton
              onClick={() => run(checkForUpdates)}
              loading={phase === "checking" || (pending && !confirmOpen)}
              disabled={inFlight}
              data-testid="updates-check"
            >
              {phase === "checking" ? t(`${K}.checking`) : t(`${K}.check`)}
            </ActionButton>
          )}
          {status?.installed_version && (
            <ActionButton kind="link" onClick={showInstalledNotes} data-testid="updates-notes-installed">
              {t(`${K}.notesInstalled`)}
            </ActionButton>
          )}
        </Line>

        {status && container && (
          <Hint>
            {t(`${K}.container`)}
            <Box component="code" sx={{ display: "block", mt: 0.5 }}>{status.container_command}</Box>
          </Hint>
        )}
        {status && !container && status.install_kind !== "checkout" && <Hint>{t(`${K}.refusals.not_a_checkout`)}</Hint>}
        {status && status.install_kind === "checkout" && !status.set_up && <Hint>{t(`${K}.refusals.not_set_up`)}</Hint>}

        {blocked && !inFlight && (
          <NetworkAccessAlert block={blocked.block} retry={() => run(blocked.action)} sx={{ py: 0.25 }} />
        )}
        {shown && !blocked && !inFlight && (
          <Typography variant="body2" data-testid="updates-refusal">
            {refusalText(shown)}
          </Typography>
        )}
        {!shown && phase === "up_to_date" && <Hint>{t(`${K}.upToDate`)}</Hint>}

        {phase === "available" && candidate && (
          <>
            <Typography variant="body2">{t(`${K}.available`, { version: candidate.version })}</Typography>
            {candidate.deps_changed && <Hint>{t(`${K}.depsChanged`)}</Hint>}
            <Line>
              <ActionButton kind="primary" onClick={() => setConfirmOpen(true)} disabled={pending} data-testid="updates-apply">
                {t(`${K}.updateNow`)}
              </ActionButton>
              {candidate.whats_new && (
                <ActionButton
                  onClick={() => setWhatsNew({ notes: candidate.whats_new, installed: false })}
                  data-testid="updates-notes"
                >
                  {t(`${K}.notes`)}
                </ActionButton>
              )}
              <ActionButton
                kind="link"
                component="a"
                href={candidate.notes_url}
                target="_blank"
                rel="noopener noreferrer"
              >
                {t(candidate.whats_new ? `${K}.releasePage` : `${K}.notes`)}
              </ActionButton>
            </Line>
          </>
        )}

        {phase === "applying" && (
          <>
            <Typography variant="body2">
              {t(`${K}.applying`, { version: apply?.to_version || "" })}
            </Typography>
            <LinearProgress />
            <Hint>
              {unreachable
                ? t(`${K}.steps.restart`)
                : t(`${K}.steps.${apply?.step || "starting"}`, { defaultValue: t(`${K}.steps.starting`) })}
            </Hint>
          </>
        )}

        {["updated", "rolled_back", "failed"].includes(phase) && apply && (
          <>
            <Line>
              <StatusPill
                tone={phase === "updated" ? "ok" : phase === "rolled_back" ? "warn" : "error"}
                label={t(`${K}.outcome.${phase}`, { version: apply.to_version, previous: apply.from_version })}
              />
              {phase === "updated" && (
                <ActionButton onClick={() => window.location.reload()}>{t(`${K}.reload`)}</ActionButton>
              )}
            </Line>
            {apply.message && <Typography variant="body2">{apply.message}</Typography>}
            {apply.stashed_files?.length > 0 && (
              <Hint>{t(`${K}.stashed`, { files: shortList(apply.stashed_files) })}</Hint>
            )}
            {apply.backup_path && <Hint>{t(`${K}.backup`, { path: apply.backup_path })}</Hint>}
          </>
        )}
      </Cluster>

      <ConfirmActionDialog
        open={confirmOpen}
        onClose={() => setConfirmOpen(false)}
        onConfirm={() => {
          setConfirmOpen(false);
          run(applyUpdate);
        }}
        title={t(`${K}.confirmTitle`, { version: candidate?.version || "" })}
        description={t(`${K}.confirmDescription`)}
        keeps={t(`${K}.confirmKeeps`)}
        confirmLabel={t(`${K}.updateNow`)}
        reversible
      />
      <WhatsNewDialog
        open={Boolean(whatsNew)}
        onClose={() => setWhatsNew(null)}
        notes={whatsNew?.notes || null}
        installed={Boolean(whatsNew?.installed)}
      />
    </SettingsPanel>
  );
};

export default UpdatesPanel;
