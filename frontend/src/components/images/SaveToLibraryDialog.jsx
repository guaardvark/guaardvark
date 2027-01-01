// frontend/src/components/images/SaveToLibraryDialog.jsx
// Puts a picture of the Image Edit page back in the library file it was opened
// from: beside it as a copy, or in its place.

import React, { useState } from "react";
import {
  Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, FormControl, InputLabel, MenuItem, Select, Slider, ToggleButton,
  ToggleButtonGroup, Typography,
} from "@mui/material";
import { saveToLibrary } from "../../api/imageEditService";

const SaveToLibraryDialog = ({ open, picture, documentId, onClose, onSaved, t }) => {
  const [saveMode, setSaveMode] = useState("copy");
  const [format, setFormat] = useState("");
  const [quality, setQuality] = useState(90);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const res = await saveToLibrary({ documentId, picture, saveMode, format, quality });
      onSaved(res.data);
      onClose();
    } catch (err) {
      setError(t("images.editor.saveFailed", { reason: err.message }));
    } finally {
      setSaving(false);
    }
  };
  return (
    <Dialog open={open} onClose={saving ? undefined : onClose} maxWidth="xs" fullWidth>
      <DialogTitle>{t("images.editor.saveTitle")}</DialogTitle>
      <DialogContent sx={{ display: "flex", flexDirection: "column", gap: 2, "&&": { pt: 1 } }}>
        <ToggleButtonGroup exclusive size="small" fullWidth value={saveMode} onChange={(_e, v) => v && setSaveMode(v)}>
          <ToggleButton value="copy">{t("images.editor.saveAsCopy")}</ToggleButton>
          <ToggleButton value="overwrite">{t("images.editor.overwrite")}</ToggleButton>
        </ToggleButtonGroup>
        <FormControl size="small" fullWidth>
          <InputLabel shrink>{t("images.editor.format")}</InputLabel>
          <Select displayEmpty notched value={format} label={t("images.editor.format")} onChange={(e) => setFormat(e.target.value)}>
            <MenuItem value="">{t("images.editor.keepOriginal")}</MenuItem>
            <MenuItem value="png">{t("images.editor.png")}</MenuItem>
            <MenuItem value="jpeg">{t("images.editor.jpeg")}</MenuItem>
            <MenuItem value="webp">{t("images.editor.webp")}</MenuItem>
          </Select>
        </FormControl>
        {(format === "jpeg" || format === "webp") && (
          <div>
            <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("images.editor.quality", { quality })}</Typography>
            <Slider size="small" value={quality} min={10} max={100} step={5} onChange={(_e, v) => setQuality(Number(v))}
              aria-label={t("images.editor.quality", { quality })} />
          </div>
        )}
        {error && <Alert severity="error">{error}</Alert>}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={saving}>{t("images.shared.cancel")}</Button>
        <Button variant="contained" onClick={save} disabled={saving}>{saving ? t("images.editor.saving") : t("images.editor.saveButton")}</Button>
      </DialogActions>
    </Dialog>
  );
};

export default SaveToLibraryDialog;
