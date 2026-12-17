// frontend/src/components/jobs/JobFields.jsx
//
// A job's settings drawn from their descriptions (fieldValues.js): long text and
// lists across the dialog, short values in a grid, switches in one line.
import React from "react";
import PropTypes from "prop-types";
import { Box, MenuItem, TextField } from "@mui/material";
import SettingChip from "../settings/ui/SettingChip";
import { fieldSx } from "./JobEditorDialog";
import { hintOf, labelOf } from "./fieldValues";
import { useUiTranslation } from "../../i18n";

const WIDE = new Set(["text", "list", "json"]);

const JobFields = ({ fields, form, onChange, readOnly }) => {
  const { t } = useUiTranslation();

  const control = (field) => {
    const wide = WIDE.has(field.type);
    const number = field.type === "int" || field.type === "float";
    const choices = field.choices && [...new Set([...field.choices.map(String), form[field.name]])].filter(Boolean);
    const placeholder = field.from_prompt ? t("jobs.fields.fromPrompt")
      : field.type === "list" ? t("jobs.fields.onePerLine")
        : field.required ? "" : t("jobs.jobEditor.default");
    return (
      <TextField
        key={field.name}
        select={Boolean(choices)}
        size="small"
        fullWidth
        type={number ? "number" : "text"}
        label={labelOf(field.name)}
        required={Boolean(field.required) && !readOnly}
        value={form[field.name] ?? ""}
        onChange={(e) => onChange(field.name, e.target.value)}
        placeholder={readOnly ? "" : placeholder}
        helperText={hintOf(field.description) || undefined}
        title={field.description || undefined}
        multiline={wide}
        minRows={field.type === "text" ? 3 : wide ? 2 : undefined}
        maxRows={wide ? 12 : undefined}
        disabled={readOnly && Boolean(choices)}
        slotProps={{
          input: { readOnly },
          htmlInput: {
            "data-testid": `job-field-${field.name}`,
            ...(number ? { min: field.min, max: field.max, step: field.type === "int" ? 1 : "any" } : {}),
          },
          inputLabel: { shrink: true },
        }}
        sx={{ ...fieldSx, gridColumn: wide ? "1 / -1" : undefined }}
      >
        {choices?.map((choice) => <MenuItem key={choice} value={choice}>{choice}</MenuItem>)}
      </TextField>
    );
  };

  const switches = fields.filter((field) => field.type === "bool");
  const valued = fields.filter((field) => field.type !== "bool");
  return (
    <>
      {valued.length > 0 && (
        <Box sx={{ display: "grid", gridTemplateColumns: { xs: "1fr", sm: "1fr 1fr" }, gap: 1.5, pt: 0.75 }}>
          {valued.map(control)}
        </Box>
      )}
      {switches.length > 0 && (
        <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.75 }}>
          {switches.map((field) => (
            <SettingChip
              key={field.name}
              label={labelOf(field.name)}
              on={Boolean(form[field.name])}
              onToggle={(next) => onChange(field.name, next)}
              tooltip={field.description || ""}
              disabled={readOnly}
              testId={`job-field-${field.name}`}
            />
          ))}
        </Box>
      )}
    </>
  );
};

JobFields.propTypes = {
  fields: PropTypes.arrayOf(PropTypes.object).isRequired,
  form: PropTypes.object.isRequired,
  onChange: PropTypes.func.isRequired,
  readOnly: PropTypes.bool,
};

export default JobFields;
