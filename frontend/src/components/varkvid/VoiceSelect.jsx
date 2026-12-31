// A voice picker for VarkVid: the person's saved (cloned) voices first, then
// Kokoro's voices by name under their accent, then the Piper voices installed
// here. Only voices this machine can render with are offered (the server
// leaves the others out). With `onHear` each voice in the list has a play button
// that reads a line without choosing it, and one beside the box plays the choice.

import React from "react";
import PropTypes from "prop-types";
import { Box, FormControl, InputLabel, ListSubheader, MenuItem, Select } from "@mui/material";
import { useUiTranslation } from "../../i18n";
import ListenButton from "./ListenButton";

const plain = (label) => String(label || "").replace(/\s*\(default\)\s*$/i, "");

export const SAVED_PREFIX = "clone:";
export const isSavedVoice = (id) => typeof id === "string" && id.startsWith(SAVED_PREFIX) && id.length > SAVED_PREFIX.length;

const VoiceSelect = ({ label, value, onChange, groups, piper, saved = [], emptyLabel, piperLabel, savedLabel, savedGoneLabel, onHear, hearState = () => "", sx }) => {
  const { t } = useUiTranslation();
  // Inside the open list: a press plays and neither chooses the voice nor closes the list.
  const swallow = (e) => e.stopPropagation();
  const listen = (id, name) => onHear && (
    <Box component="span" sx={{ ml: "auto", pl: 2 }} onClick={swallow} onMouseDown={swallow} onMouseUp={swallow}>
      <ListenButton tabIndex={-1} label={t("varkvid.hear.voice", { voice: name })} state={hearState(id)} onClick={() => onHear(id)} />
    </Box>
  );
  const names = new Map();
  saved.forEach((v) => names.set(v.id, `${v.label} · ${savedLabel}`));
  groups.forEach((group) => group.voices.forEach((v) => names.set(v.id, `${plain(v.label)} · ${group.label}`)));
  const known = names.has(value) || piper.includes(value);
  const items = [<MenuItem key="" value="">{emptyLabel}{listen("", emptyLabel)}</MenuItem>];
  // A voice the plan names that is not installed here stays visible until the person changes it.
  // A saved voice that cannot be used now says so; a render with it is refused, never revoiced.
  const shown = (id) => (isSavedVoice(id) && savedGoneLabel ? savedGoneLabel(id.slice(SAVED_PREFIX.length)) : id);
  if (value && !known) items.push(<MenuItem key={value} value={value}>{shown(value)}</MenuItem>);
  if (saved.length) {
    items.push(<ListSubheader key="g:saved" sx={{ lineHeight: "30px" }}>{savedLabel}</ListSubheader>);
    saved.forEach((v) => items.push(<MenuItem key={v.id} value={v.id} sx={{ pl: 3 }}>{v.label}{listen(v.id, v.label)}</MenuItem>));
  }
  groups.forEach((group) => {
    items.push(<ListSubheader key={`g:${group.label}`} sx={{ lineHeight: "30px" }}>{group.label}</ListSubheader>);
    group.voices.forEach((v) => items.push(<MenuItem key={v.id} value={v.id} sx={{ pl: 3 }}>{plain(v.label)}{listen(v.id, plain(v.label))}</MenuItem>));
  });
  if (piper.length) {
    items.push(<ListSubheader key="g:piper" sx={{ lineHeight: "30px" }}>{piperLabel}</ListSubheader>);
    piper.forEach((id) => items.push(<MenuItem key={id} value={id} sx={{ pl: 3 }}>{id}{listen(id, id)}</MenuItem>));
  }
  const chosen = value ? names.get(value) || shown(value) : emptyLabel;
  const box = (
    <FormControl size="small" sx={onHear ? { flex: 1, minWidth: 0 } : sx}>
      <InputLabel shrink>{label}</InputLabel>
      <Select
        notched
        displayEmpty
        label={label}
        value={value || ""}
        onChange={(e) => onChange(e.target.value)}
        renderValue={(selected) => (selected ? names.get(selected) || shown(selected) : emptyLabel)}
        MenuProps={{ slotProps: { paper: { sx: { maxHeight: 420 } } } }}
      >
        {items}
      </Select>
    </FormControl>
  );
  if (!onHear) return box;
  return (
    <Box sx={{ display: "flex", alignItems: "center", gap: 0.5, ...sx }}>
      {box}
      <ListenButton size={22} label={t("varkvid.hear.voice", { voice: chosen })} state={hearState(value || "")} onClick={() => onHear(value || "")} />
    </Box>
  );
};

VoiceSelect.propTypes = {
  label: PropTypes.string.isRequired,
  value: PropTypes.string,
  onChange: PropTypes.func.isRequired,
  groups: PropTypes.array.isRequired,
  piper: PropTypes.array.isRequired,
  // Saved (cloned) voices as {id, label}; ids are "clone:<clip file>".
  saved: PropTypes.array,
  emptyLabel: PropTypes.string.isRequired,
  piperLabel: PropTypes.string.isRequired,
  savedLabel: PropTypes.string,
  // (clip file name) => text for a saved voice that is not in `saved`.
  savedGoneLabel: PropTypes.func,
  // (voice id, "" for the automatic choice) => plays it; hearState(id) is "", "loading" or "playing".
  onHear: PropTypes.func,
  hearState: PropTypes.func,
  sx: PropTypes.object,
};

export default VoiceSelect;
