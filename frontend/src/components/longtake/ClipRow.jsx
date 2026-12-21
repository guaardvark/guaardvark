// The row a clip-by-clip take is edited in: its pictures in order, the note
// between each pair (and one for the ending), and under each picture the clip
// it opens: its state, Play, Redo and any earlier versions kept. Every picture
// is one 5-second clip; the take is as long as the row.
import React, { useEffect, useState } from "react";
import { Box, Button, Chip, IconButton, Menu, MenuItem, TextField, Tooltip, Typography } from "@mui/material";
import ArrowBackIcon from "@mui/icons-material/ArrowBack";
import ArrowForwardIcon from "@mui/icons-material/ArrowForward";
import AddIcon from "@mui/icons-material/Add";
import { useUiTranslation } from "../../i18n";
import { longTakeFileUrl } from "../../api/longTakeService";
import { orderAfterMove } from "./keyframeOrder";
import { clipLabelKey } from "./clips";

const STATE_COLOR = { ready: "success", out_of_date: "warning", making: "info", failed: "error" };
const CARD_WIDTH = 190;

// A note box that keeps what is typed until the person leaves it, then saves once.
const NoteField = ({ label, help, value, disabled, onSave }) => {
  const [draft, setDraft] = useState(value || "");
  useEffect(() => setDraft(value || ""), [value]);
  const { t } = useUiTranslation();
  return (
    <TextField
      variant="filled"
      size="small"
      multiline
      minRows={2}
      maxRows={5}
      label={label}
      helperText={help}
      placeholder={t("longTake.clips.notePlaceholder")}
      value={draft}
      disabled={disabled}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={() => { if (draft.trim() !== (value || "").trim()) onSave(draft.trim()); }}
      sx={{ width: 200, flexShrink: 0, alignSelf: "flex-start" }}
    />
  );
};

const ClipRow = ({
  take, locked, selected, noteTools,
  onSelect, onNote, onAddPicture, onReplacePicture, onDelete, onMove, onRedo, onPick, onDeleteVersion, onBetween,
  onSettleBetween,
}) => {
  const { t } = useUiTranslation();
  const [addAnchor, setAddAnchor] = useState(null);
  const [versionsFor, setVersionsFor] = useState(null); // { anchorEl, index }
  const keyframes = take?.plan?.keyframes || [];
  const segments = take?.plan?.segments || [];
  const aspect = (take?.settings?.width || 16) / (take?.settings?.height || 9);
  const openVersions = versionsFor ? segments[versionsFor.index]?.versions || [] : [];
  // Pictures painted between two others, waiting for the person to use or discard them.
  const proposals = take?.plan?.proposals || [];

  const move = (position, step) => {
    const order = orderAfterMove(keyframes.length, position, step);
    if (order) onMove(order.map((p) => keyframes[p].index));
  };

  return (
    <Box sx={{ display: "flex", alignItems: "flex-start", gap: 1, p: 1.5, overflowX: "auto", height: "100%", boxSizing: "border-box" }}>
      {keyframes.map((k, position) => {
        const seg = segments[position] || {};
        const last = position === keyframes.length - 1;
        const versions = seg.versions || [];
        return (
          <React.Fragment key={k.id || k.index}>
            <Box data-testid="clip-card" sx={{ width: CARD_WIDTH, flexShrink: 0 }}>
              <Box sx={{ position: "relative", width: "100%", aspectRatio: String(aspect), borderRadius: 1.5, overflow: "hidden",
                bgcolor: "action.hover", outline: selected === position ? "2px solid" : "none", outlineColor: "primary.main" }}>
                {k.url ? (
                  <img src={longTakeFileUrl(k.url)} alt={t("longTake.clips.pictureNumber", { number: position + 1 })}
                    style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }} />
                ) : (
                  <Typography variant="caption" sx={{ p: 1, display: "block", opacity: 0.8 }}>{k.frame}</Typography>
                )}
              </Box>
              <Box sx={{ display: "flex", alignItems: "center", gap: 0.25, mt: 0.5 }}>
                <Typography variant="caption" sx={{ fontWeight: "bold", flex: 1 }}>
                  {t("longTake.clips.pictureNumber", { number: position + 1 })}
                </Typography>
                <Tooltip title={t("longTake.clips.moveEarlier")}>
                  <span>
                    <IconButton size="small" aria-label={t("longTake.clips.moveEarlier")}
                      disabled={locked || position === 0} onClick={() => move(position, -1)}>
                      <ArrowBackIcon sx={{ fontSize: 16 }} />
                    </IconButton>
                  </span>
                </Tooltip>
                <Tooltip title={t("longTake.clips.moveLater")}>
                  <span>
                    <IconButton size="small" aria-label={t("longTake.clips.moveLater")}
                      disabled={locked || last} onClick={() => move(position, 1)}>
                      <ArrowForwardIcon sx={{ fontSize: 16 }} />
                    </IconButton>
                  </span>
                </Tooltip>
              </Box>
              <Box sx={{ display: "flex", gap: 0.5, flexWrap: "wrap", "& .MuiButton-root": { minWidth: 0, px: 0.75, textTransform: "none" } }}>
                <Button size="small" disabled={locked} onClick={() => onReplacePicture(k.index)}>{t("longTake.clips.change")}</Button>
                <Button size="small" color="inherit" disabled={locked || keyframes.length <= 1}
                  onClick={(e) => onDelete(k.index, e.currentTarget)}>{t("longTake.clips.delete")}</Button>
              </Box>
              <Box sx={{ display: "flex", alignItems: "center", gap: 0.5, flexWrap: "wrap", mt: 0.5,
                "& .MuiButton-root": { minWidth: 0, px: 0.75, textTransform: "none" } }}>
                <Typography variant="caption" sx={{ opacity: 0.7 }}>{t("longTake.clips.clipNumber", { number: position + 1 })}</Typography>
                <Chip size="small" data-testid="clip-state" color={STATE_COLOR[seg.state] || "default"}
                  variant={seg.state === "ready" ? "filled" : "outlined"} label={t(clipLabelKey(seg.state))} />
                {seg.url && <Button size="small" onClick={() => onSelect(position)}>{t("longTake.clips.play")}</Button>}
                {seg.url && (
                  <Tooltip title={t("longTake.clips.redoHelp")}>
                    <span>
                      <Button size="small" disabled={locked} onClick={() => onRedo(position)}>{t("longTake.clips.redo")}</Button>
                    </span>
                  </Tooltip>
                )}
                {versions.length > 0 && (
                  <Button size="small" color="inherit" onClick={(e) => setVersionsFor({ anchorEl: e.currentTarget, index: position })}>
                    {t("longTake.clips.versions", { count: versions.length })}
                  </Button>
                )}
              </Box>
              {seg.state === "failed" && seg.error && (
                <Typography variant="caption" color="error" sx={{ display: "block" }}>{seg.error}</Typography>
              )}
            </Box>
            <Box sx={{ display: "flex", flexDirection: "column", gap: 0.5, flexShrink: 0 }}>
              <NoteField
                label={last ? t("longTake.clips.ending") : t("longTake.clips.noteBetween", { from: position + 1, to: position + 2 })}
                help={last ? t("longTake.clips.endingHelp") : undefined}
                value={seg.motion}
                disabled={locked}
                onSave={(text) => onNote(position, text)}
              />
              {noteTools && noteTools(position)}
              {!last && seg.shares_little && (
                <Box sx={{ width: 200 }}>
                  <Typography variant="caption" color="warning.main" sx={{ display: "block" }}>
                    {t("longTake.clips.sharesLittle")}
                  </Typography>
                  <Button size="small" disabled={locked} onClick={() => onBetween(position)} sx={{ textTransform: "none", px: 0.75 }}>
                    {t("longTake.clips.between")}
                  </Button>
                </Box>
              )}
              {proposals.filter((x) => x.after_index === position).map((x) => (
                <Box key={x.id} sx={{ width: 200, p: 0.75, borderRadius: 1.5, border: "1px dashed", borderColor: "divider" }}>
                  <img src={longTakeFileUrl(x.url)} alt="" style={{ width: "100%", display: "block", borderRadius: 4 }} />
                  <Typography variant="caption" sx={{ display: "block", mt: 0.5 }}>
                    {t("longTake.clips.proposalHelp", { from: position + 1, to: position + 2 })}
                  </Typography>
                  <Box sx={{ display: "flex", gap: 0.5, "& .MuiButton-root": { textTransform: "none", px: 0.75, minWidth: 0 } }}>
                    <Button size="small" variant="contained" disabled={locked} onClick={() => onSettleBetween(x.id, true)}>
                      {t("longTake.clips.proposalUse")}
                    </Button>
                    <Button size="small" color="inherit" disabled={locked} onClick={() => onSettleBetween(x.id, false)}>
                      {t("longTake.clips.proposalDiscard")}
                    </Button>
                  </Box>
                </Box>
              ))}
            </Box>
          </React.Fragment>
        );
      })}
      <Button variant="outlined" startIcon={<AddIcon />} onClick={(e) => setAddAnchor(e.currentTarget)}
        sx={{ flexShrink: 0, alignSelf: "flex-start", whiteSpace: "nowrap", textTransform: "none" }}>
        {t("longTake.clips.addPicture")}
      </Button>
      <Menu anchorEl={addAnchor} open={Boolean(addAnchor)} onClose={() => setAddAnchor(null)}>
        <MenuItem onClick={() => { setAddAnchor(null); onAddPicture("library"); }}>{t("longTake.clips.addFromLibrary")}</MenuItem>
        <MenuItem onClick={() => { setAddAnchor(null); onAddPicture("describe"); }}>{t("longTake.clips.addDescribe")}</MenuItem>
      </Menu>
      <Menu anchorEl={versionsFor?.anchorEl || null} open={Boolean(versionsFor)} onClose={() => setVersionsFor(null)}>
        {openVersions.flatMap((v, n) => [
          <MenuItem key={`use-${v.id}`} disabled={locked}
            onClick={() => { const at = versionsFor.index; setVersionsFor(null); onPick(at, v.id); }}>
            {t("longTake.clips.useVersion", { number: n + 1 })}
          </MenuItem>,
          <MenuItem key={`delete-${v.id}`} disabled={locked}
            onClick={() => { const at = versionsFor.index; setVersionsFor(null); onDeleteVersion(at, v.id); }}>
            {t("longTake.clips.deleteVersion", { number: n + 1 })}
          </MenuItem>,
        ])}
      </Menu>
    </Box>
  );
};

export default ClipRow;
