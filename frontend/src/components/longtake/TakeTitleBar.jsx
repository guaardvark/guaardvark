// The take's name at the top of the take card: typed in place, kept with the
// save icon (or Enter), and the load icon opens the list of takes to pick one
// or start a new one. A new take's name is passed to the owner on save and is
// kept when the take is planned.

import React, { useEffect, useMemo, useState } from "react";
import PropTypes from "prop-types";
import {
  Box,
  Button,
  Chip,
  Dialog,
  DialogContent,
  DialogTitle,
  IconButton,
  InputBase,
  List,
  ListItemButton,
  ListItemText,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import SaveOutlinedIcon from "@mui/icons-material/SaveOutlined";
import FolderOpenOutlinedIcon from "@mui/icons-material/FolderOpenOutlined";
import AddIcon from "@mui/icons-material/Add";
import { useUiTranslation } from "../../i18n";

const seconds = (value) => String(Math.round(Number(value) * 100) / 100);

const TakeTitleBar = ({ title, takes, currentId, disabled, onSave, onOpen, actions }) => {
  const { t } = useUiTranslation();
  const [draft, setDraft] = useState(title || "");
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState("");
  useEffect(() => setDraft(title || ""), [title, currentId]);
  const changed = draft.trim() && draft.trim() !== (title || "");
  const save = () => {
    if (changed) onSave(draft.trim());
  };
  const shown = useMemo(() => {
    const words = search.trim().toLowerCase();
    return takes.filter((row) => !words || `${row.title || ""} ${row.brief || ""}`.toLowerCase().includes(words));
  }, [takes, search]);
  const pick = (id) => {
    setLoading(false);
    setSearch("");
    onOpen(id);
  };
  return (
    <Box sx={{ display: "flex", alignItems: "center", gap: 0.5 }}>
      <InputBase
        value={draft}
        placeholder={t(currentId ? "longTake.titleBar.untitled" : "longTake.titleBar.newTake")}
        disabled={disabled}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={save}
        onKeyDown={(e) => {
          if (e.key === "Enter") save();
          else if (e.key === "Escape") setDraft(title || "");
        }}
        inputProps={{ "aria-label": t("longTake.titleBar.label"), maxLength: 120 }}
        sx={{
          flex: 1,
          minWidth: 0,
          fontSize: 18,
          fontWeight: 600,
          px: 1,
          py: 0.25,
          borderRadius: 1,
          "&:hover": { bgcolor: "action.hover" },
          "&.Mui-focused": { bgcolor: "action.selected" },
        }}
      />
      <Tooltip title={t("longTake.titleBar.save")}>
        <span>
          <IconButton aria-label={t("longTake.titleBar.save")} disabled={disabled || !changed} onClick={save} size="small">
            <SaveOutlinedIcon fontSize="small" />
          </IconButton>
        </span>
      </Tooltip>
      <Tooltip title={t("longTake.titleBar.load")}>
        <IconButton aria-label={t("longTake.titleBar.load")} onClick={() => setLoading(true)} size="small">
          <FolderOpenOutlinedIcon fontSize="small" />
        </IconButton>
      </Tooltip>
      {currentId && (
        <Tooltip title={t("longTake.titleBar.newTake")}>
          <IconButton aria-label={t("longTake.titleBar.newTake")} onClick={() => pick("")} size="small">
            <AddIcon fontSize="small" />
          </IconButton>
        </Tooltip>
      )}
      {actions}
      <Dialog open={loading} onClose={() => setLoading(false)} maxWidth="sm" fullWidth>
        <DialogTitle sx={{ display: "flex", alignItems: "center", gap: 1 }}>
          <Box sx={{ flex: 1 }}>{t("longTake.titleBar.loadTitle")}</Box>
          <Button size="small" startIcon={<AddIcon />} onClick={() => pick("")} sx={{ textTransform: "none" }}>
            {t("longTake.titleBar.newTake")}
          </Button>
        </DialogTitle>
        <DialogContent dividers sx={{ pt: 1 }}>
          <TextField
            autoFocus
            fullWidth
            size="small"
            placeholder={t("longTake.titleBar.search")}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            sx={{ mb: 1 }}
          />
          {shown.length ? (
            <List dense disablePadding>
              {shown.map((row) => (
                <ListItemButton key={row.id} selected={row.id === currentId} onClick={() => pick(row.id)} sx={{ borderRadius: 1 }}>
                  <ListItemText
                    primary={row.title || row.brief?.slice(0, 80) || t("longTake.picker.untitled")}
                    secondary={[
                      t("longTake.picker.seconds", { seconds: seconds(row.duration_s) }),
                      row.updated_at ? new Date(row.updated_at).toLocaleString() : "",
                    ].filter(Boolean).join(" · ")}
                  />
                  {row.method === "clips" && row.clips_total > 0 ? (
                    <Chip size="small" variant="outlined"
                      label={t("longTake.clips.listReady", { ready: row.clips_ready ?? 0, total: row.clips_total })}
                      sx={{ height: 20 }} />
                  ) : row.status ? (
                    <Chip size="small" variant="outlined" label={t(`longTake.status.${row.status}`, { defaultValue: row.status })} sx={{ height: 20 }} />
                  ) : null}
                </ListItemButton>
              ))}
            </List>
          ) : (
            <Typography variant="body2" sx={{ opacity: 0.6, py: 2, textAlign: "center" }}>{t("longTake.titleBar.none")}</Typography>
          )}
        </DialogContent>
      </Dialog>
    </Box>
  );
};

TakeTitleBar.propTypes = {
  title: PropTypes.string,
  takes: PropTypes.array.isRequired,
  currentId: PropTypes.string,
  disabled: PropTypes.bool,
  onSave: PropTypes.func.isRequired,
  onOpen: PropTypes.func.isRequired,
  actions: PropTypes.node,
};

export default TakeTitleBar;
