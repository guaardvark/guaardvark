// frontend/src/components/models/CommercialBlock.jsx
import React, { useEffect, useState } from "react";
import {
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Link,
  Tooltip,
  Typography,
} from "@mui/material";
import BlockIcon from "@mui/icons-material/Block";
import FactCheckIcon from "@mui/icons-material/FactCheck";
import { acknowledgeCommercialLicense } from "../../api/settingsService";
import { useUiTranslation } from "../../i18n";

/**
 * How the model lists and generation pages show a model that Commercial-safe
 * models (Settings > Generation) refuses. Nothing here renders while the
 * setting is off: the backend marks no row and refuses nothing.
 *
 * A row carries `commercial_blocked`, the sentence `commercial_block_reason`
 * and, when the license can be acknowledged, `commercial_ack`
 * ({key, kind, name, condition, url}; kind "conditional" or "unknown"). A
 * refused request carries the same object (licenseAckFrom). With it the chip
 * is a button: it opens the license's conditions and "I meet these
 * conditions" records the acknowledgement for every model under that
 * license. Without it (a non-commercial license) the chip only explains.
 */
export const isCommercialBlocked = (row) => Boolean(row?.commercial_blocked);

const ACKNOWLEDGED_EVENT = "guaardvark:commercial-licence-acknowledged";

/** Refetch a model list when a license is acknowledged anywhere on the page. */
export const useCommercialAckRefresh = (refresh) => {
  useEffect(() => {
    if (typeof refresh !== "function") return undefined;
    const onAcknowledged = () => refresh();
    window.addEventListener(ACKNOWLEDGED_EVENT, onAcknowledged);
    return () => window.removeEventListener(ACKNOWLEDGED_EVENT, onAcknowledged);
  }, [refresh]);
};

/**
 * The acknowledgement a refused request offers, wherever its route put it
 * (error.details.license, a failure record's license, or the body's own).
 * @param {object} body  a failed API response body
 * @returns {object|null}
 */
export const licenseAckFrom = (body) => {
  const error = body?.error && typeof body.error === "object" ? body.error : null;
  const ack =
    error?.details?.license ||
    error?.details?.failure?.license ||
    error?.context?.failure?.license ||
    body?.data?.failure?.license ||
    body?.failure?.license ||
    body?.license;
  return ack && typeof ack === "object" && ack.key ? ack : null;
};

export const CommercialAckDialog = ({ ack, open, onClose, onAcknowledged }) => {
  const { t } = useUiTranslation();
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  if (!ack) return null;
  const unknown = ack.kind === "unknown";

  const confirm = async () => {
    setSaving(true);
    setFailed(false);
    const result = await acknowledgeCommercialLicense(ack);
    setSaving(false);
    if (result?.error) {
      setFailed(true);
      return;
    }
    window.dispatchEvent(new CustomEvent(ACKNOWLEDGED_EVENT, { detail: { key: ack.key } }));
    onAcknowledged?.(ack);
    onClose?.();
  };

  return (
    <Dialog open={Boolean(open)} onClose={onClose} maxWidth="sm" fullWidth data-testid="commercial-ack-dialog">
      <DialogTitle>
        {unknown ? t("models.commercialAck.titleUnknown") : t("models.commercialAck.title", { name: ack.name })}
      </DialogTitle>
      <DialogContent dividers>
        <Typography variant="body2" sx={{ mb: 1.5 }}>
          {unknown
            ? t("models.commercialAck.bodyUnknown")
            : t("models.commercialAck.body")}
        </Typography>
        {ack.condition && (
          <Typography variant="body2" sx={{ fontWeight: 500, mb: 1.5 }}>
            {ack.condition}
          </Typography>
        )}
        {ack.url && (
          <Link href={ack.url} target="_blank" rel="noreferrer noopener" variant="body2">
            {t("models.commercialAck.readLicence")}
          </Link>
        )}
        <Typography variant="caption" sx={{ display: "block", color: "text.secondary", mt: 1.5 }}>
          {unknown ? t("models.commercialAck.scopeUnknown") : t("models.commercialAck.scope")}
        </Typography>
        {failed && (
          <Typography variant="caption" color="error" sx={{ display: "block", mt: 1 }}>
            {t("models.commercialAck.notSaved")}
          </Typography>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={saving}>
          {t("dialogs.shared.cancel")}
        </Button>
        <Button variant="contained" onClick={confirm} disabled={saving} data-testid="commercial-ack-confirm">
          {unknown ? t("models.commercialAck.confirmUnknown") : t("models.commercialAck.confirm")}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

export const CommercialBlockChip = ({ row, sx, onAcknowledged }) => {
  const { t } = useUiTranslation();
  const [open, setOpen] = useState(false);
  if (!isCommercialBlocked(row)) return null;
  const ack = row.commercial_ack;
  if (!ack) {
    return (
      <Tooltip title={row.commercial_block_reason || ""}>
        <Chip
          icon={<BlockIcon />}
          label={t("models.shared.notCommercial")}
          size="small"
          color="warning"
          variant="outlined"
          data-testid="commercial-blocked-chip"
          sx={sx}
        />
      </Tooltip>
    );
  }
  return (
    <>
      <Tooltip title={row.commercial_block_reason || ""}>
        <Chip
          icon={<FactCheckIcon />}
          label={t("models.commercialAck.review")}
          size="small"
          color="warning"
          variant="outlined"
          clickable
          onClick={(event) => {
            event.stopPropagation();
            setOpen(true);
          }}
          data-testid="commercial-ack-chip"
          sx={sx}
        />
      </Tooltip>
      <CommercialAckDialog ack={ack} open={open} onClose={() => setOpen(false)} onAcknowledged={onAcknowledged} />
    </>
  );
};

export const CommercialBlockNote = ({ row, sx }) => {
  if (!isCommercialBlocked(row) || !row.commercial_block_reason) return null;
  return (
    <Typography
      component="span"
      variant="caption"
      data-testid="commercial-blocked-reason"
      sx={{ color: "warning.main", display: "block", mt: 0.5, ...sx }}
    >
      {row.commercial_block_reason}
    </Typography>
  );
};

/**
 * The action on a refused generation's error: opens the license and, once it
 * is acknowledged, runs `retry` (the same request again).
 */
export const CommercialAckAction = ({ ack, retry }) => {
  const { t } = useUiTranslation();
  const [open, setOpen] = useState(false);
  if (!ack) return null;
  return (
    <>
      <Button color="inherit" size="small" onClick={() => setOpen(true)} data-testid="commercial-ack-action">
        {t("models.commercialAck.review")}
      </Button>
      <CommercialAckDialog ack={ack} open={open} onClose={() => setOpen(false)} onAcknowledged={() => retry?.()} />
    </>
  );
};
