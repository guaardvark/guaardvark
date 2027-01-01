// frontend/src/components/images/MadeStrip.jsx
// The pictures the Image Edit page made, newest first, in one row along the
// bottom. Choosing one puts it in the middle of the page.

import React, { useState } from "react";
import { Box, ButtonBase, IconButton, Tooltip, Typography } from "@mui/material";
import { Close as CloseIcon, Tune as TuneIcon } from "@mui/icons-material";
import ConfirmPopover from "../common/ConfirmPopover";
import { thumbnailUrl } from "../../api/imageEditService";
import { guardedMediaSrc } from "../../utils/assetGuard";
import { runLabel } from "./EditRunsPanel";

const Made = ({ run, selected, fresh, onSelect, onAdjust, onDelete, t }) => {
  const [confirmAt, setConfirmAt] = useState(null);
  const label = runLabel(run, t);
  const when = new Date((run.created || 0) * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const kind = run.result.stage === "scene" ? t("imageEdit.history.scene") : t(`imageEdit.modes.${run.mode}`);
  return (
    <Box sx={{ flex: "0 0 auto", width: 112 }}>
      <Tooltip title={`${label} · ${when}`}>
        <ButtonBase focusRipple onClick={() => onSelect(run)} aria-pressed={selected} aria-label={`${kind}: ${label}, ${when}`}
          sx={{ display: "block", width: "100%", height: 76, borderRadius: 1, overflow: "hidden", border: "2px solid",
            borderColor: selected ? "primary.main" : fresh ? "success.main" : "transparent", bgcolor: "grey.900",
            "&.Mui-focusVisible": { borderColor: "primary.light" } }}>
          <Box component="img" src={guardedMediaSrc(thumbnailUrl(run.result.image_url))} alt="" loading="lazy"
            sx={{ width: "100%", height: "100%", objectFit: "cover", objectPosition: "50% 15%", display: "block" }} />
        </ButtonBase>
      </Tooltip>
      <Box sx={{ display: "flex", alignItems: "center" }}>
        <Typography variant="caption" noWrap sx={{ flex: 1, minWidth: 0, color: "text.secondary", fontSize: "0.68rem" }}>{kind}</Typography>
        <Tooltip title={t("imageEdit.history.adjust")}>
          <IconButton size="small" sx={{ p: 0.25 }} aria-label={t("imageEdit.history.adjust")} onClick={() => onAdjust(run)}>
            <TuneIcon sx={{ fontSize: 15 }} />
          </IconButton>
        </Tooltip>
        <Tooltip title={t("imageEdit.history.delete")}>
          <IconButton size="small" sx={{ p: 0.25 }} aria-label={t("imageEdit.history.delete")} aria-haspopup="dialog"
            onClick={(e) => setConfirmAt(e.currentTarget)}>
            <CloseIcon sx={{ fontSize: 15 }} />
          </IconButton>
        </Tooltip>
      </Box>
      <ConfirmPopover
        anchorEl={confirmAt}
        message={t("imageEdit.history.deleteConfirm")}
        confirmLabel={t("imageEdit.history.deleteAction")}
        onConfirm={() => onDelete(run)}
        onClose={() => setConfirmAt(null)}
      />
    </Box>
  );
};

const MadeStrip = ({ runs, selectedId, freshIds, onSelect, onAdjust, onDelete, t }) => {
  const made = runs.filter((r) => r.status === "done" && r.result?.image_url);
  if (!made.length) {
    return <Typography variant="body2" sx={{ color: "text.secondary", p: 1 }}>{t("imageEdit.made.empty")}</Typography>;
  }
  return (
    <Box sx={{ display: "flex", gap: 1, overflowX: "auto", overflowY: "hidden", p: 0.5, minWidth: 0 }}>
      {made.map((run) => (
        <Made key={run.id} run={run} selected={run.id === selectedId} fresh={freshIds.has(run.id)} onSelect={onSelect}
          onAdjust={onAdjust} onDelete={onDelete} t={t} />
      ))}
    </Box>
  );
};

export default MadeStrip;
