// A voice picker for VarkVid: Kokoro's voices by name under their accent, then
// the Piper voices installed here. Only voices this machine can render with
// are offered (the server leaves the others out).

import React from "react";
import PropTypes from "prop-types";
import { FormControl, InputLabel, ListSubheader, MenuItem, Select } from "@mui/material";

const plain = (label) => String(label || "").replace(/\s*\(default\)\s*$/i, "");

const VoiceSelect = ({ label, value, onChange, groups, piper, emptyLabel, piperLabel, sx }) => {
  const names = new Map();
  groups.forEach((group) => group.voices.forEach((v) => names.set(v.id, `${plain(v.label)} · ${group.label}`)));
  const known = names.has(value) || piper.includes(value);
  const items = [<MenuItem key="" value="">{emptyLabel}</MenuItem>];
  // A voice the plan names that is not installed here stays visible until the person changes it.
  if (value && !known) items.push(<MenuItem key={value} value={value}>{value}</MenuItem>);
  groups.forEach((group) => {
    items.push(<ListSubheader key={`g:${group.label}`} sx={{ lineHeight: "30px" }}>{group.label}</ListSubheader>);
    group.voices.forEach((v) => items.push(<MenuItem key={v.id} value={v.id} sx={{ pl: 3 }}>{plain(v.label)}</MenuItem>));
  });
  if (piper.length) {
    items.push(<ListSubheader key="g:piper" sx={{ lineHeight: "30px" }}>{piperLabel}</ListSubheader>);
    piper.forEach((id) => items.push(<MenuItem key={id} value={id} sx={{ pl: 3 }}>{id}</MenuItem>));
  }
  return (
    <FormControl size="small" sx={sx}>
      <InputLabel shrink>{label}</InputLabel>
      <Select
        notched
        displayEmpty
        label={label}
        value={value || ""}
        onChange={(e) => onChange(e.target.value)}
        renderValue={(selected) => (selected ? names.get(selected) || selected : emptyLabel)}
        MenuProps={{ slotProps: { paper: { sx: { maxHeight: 420 } } } }}
      >
        {items}
      </Select>
    </FormControl>
  );
};

VoiceSelect.propTypes = {
  label: PropTypes.string.isRequired,
  value: PropTypes.string,
  onChange: PropTypes.func.isRequired,
  groups: PropTypes.array.isRequired,
  piper: PropTypes.array.isRequired,
  emptyLabel: PropTypes.string.isRequired,
  piperLabel: PropTypes.string.isRequired,
  sx: PropTypes.object,
};

export default VoiceSelect;
