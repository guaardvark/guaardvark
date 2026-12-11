// The LoRAs and text encoder a person adds to a video model's clips. The Video
// page places the chips and the encoder select itself; Music Video, Film Crew
// and Long Take use the panel, which also loads the model list.

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { Box, FormControl, InputLabel, MenuItem, Select, Tooltip, Typography } from "@mui/material";
import { InfoOutlined } from "@mui/icons-material";
import { SettingChip, Line } from "../settings/ui";
import { applicableAdapters, applicableEncoders } from "../../utils/videoAdapters";
import { useModelsChanged } from "../../stores/useModelDownloadsStore";
import { useUiTranslation } from "../../i18n";

const infoSx = { fontSize: 15, color: "text.secondary", verticalAlign: "middle", ml: 0 };

/**
 * Installed LoRA and user text encoder rows from GET /batch-video/models,
 * reloaded when a video model is installed or removed. `enabled` false
 * loads nothing (the page already has the rows).
 * `activeI2v` is the image-to-video model a page gets when it names none.
 * @returns {{ rows: Array<object>, activeI2v: string, reload: function }}
 */
export function useVideoModelRows(enabled = true) {
  const [rows, setRows] = useState([]);
  const [activeI2v, setActiveI2v] = useState("");
  const reload = useCallback(async () => {
    if (!enabled) return;
    try {
      const res = await fetch("/api/batch-video/models");
      const data = res.ok ? await res.json() : null;
      setRows(data?.data?.models || []);
      setActiveI2v(data?.data?.active_i2v || "");
    } catch {
      setRows([]);
    }
  }, [enabled]);
  useEffect(() => {
    reload();
  }, [reload]);
  useModelsChanged("video", reload);
  return { rows, activeI2v, reload };
}

/**
 * What the panel offers for the models a video renders with: a LoRA or encoder
 * made for any of them. `adapters` rows carry `forModels`, the ids they fit.
 * @param {Array<object>} rows    every row of GET /batch-video/models
 * @param {Array<string>} models  generation model ids
 */
export function offeredFor(rows, models) {
  const ids = (models || []).filter(Boolean);
  const byId = Object.fromEntries((rows || []).map((m) => [m.id, m]));
  const loras = (rows || []).filter((m) => m.type === "lora" && m.is_ready);
  const encoders = (rows || []).filter((m) => m.type === "encoder" && m.user && m.is_ready);
  const adapters = new Map();
  const texts = new Map();
  ids.forEach((model) => {
    applicableAdapters(loras, model, byId[model]?.capabilities?.speed_profiles).forEach((a) => {
      const row = adapters.get(a.id) || { ...a, forModels: [] };
      row.forModels.push(model);
      adapters.set(a.id, row);
    });
    applicableEncoders(encoders, model).forEach((e) => texts.set(e.id, e));
  });
  return { adapters: [...adapters.values()], encoders: [...texts.values()], names: (id) => byId[id]?.name || id };
}

/**
 * One toggle chip per LoRA, on one wrapping line with the hint mark.
 * @param {Array<object>} adapters  rows to offer
 * @param {Array<string>} selected  ids that are on
 * @param {function} onToggle       called with (id, nextOn)
 * @param {function} [tooltipFor]   row -> tooltip text
 */
export const VideoAdapterChips = ({ adapters, selected, onToggle, tooltipFor, disabled = false }) => {
  const { t } = useUiTranslation();
  if (!adapters?.length) return null;
  return (
    <Line>
      {adapters.map((a) => {
        const on = (selected || []).includes(a.id);
        return (
          <SettingChip
            key={a.id}
            label={a.name}
            on={on}
            disabled={disabled}
            tooltip={tooltipFor ? tooltipFor(a) : ""}
            onToggle={() => onToggle(a.id, !on)}
          />
        );
      })}
      <Tooltip title={t("videoGenerator.clip.adaptersHint")} arrow>
        <InfoOutlined sx={infoSx} />
      </Tooltip>
    </Line>
  );
};

/**
 * The text encoder select: the model's shipped one, or one the person added.
 * @param {Array<object>} encoders  rows to offer
 * @param {string} value            chosen encoder id ("" = shipped)
 * @param {function} onChange       called with the id
 */
export const VideoTextEncoderSelect = ({ encoders, value, onChange, disabled = false }) => {
  const { t } = useUiTranslation();
  if (!encoders?.length) return null;
  return (
    <Box sx={{ display: "flex", alignItems: "center", gap: 0.5 }}>
      <FormControl size="small" fullWidth disabled={disabled}>
        <InputLabel>{t("videoGenerator.clip.textEncoder")}</InputLabel>
        <Select
          value={encoders.some((e) => e.id === value) ? value : ""}
          label={t("videoGenerator.clip.textEncoder")}
          onChange={(e) => onChange(e.target.value)}
        >
          <MenuItem value="">{t("videoGenerator.clip.shippedEncoder")}</MenuItem>
          {encoders.map((e) => (
            <MenuItem key={e.id} value={e.id}>
              {e.name}
            </MenuItem>
          ))}
        </Select>
      </FormControl>
      <Tooltip title={t("videoGenerator.clip.encodersHint")} arrow>
        <InfoOutlined fontSize="small" sx={{ color: "text.secondary", flexShrink: 0 }} />
      </Tooltip>
    </Box>
  );
};

/** The picks a page saves: only what is still offered, in the stored shape. */
export function loraChoicePayload(value, offered) {
  const adapters = (value?.adapters || []).filter((a) => offered.adapters.some((o) => o.id === a.id));
  const encoder = offered.encoders.some((e) => e.id === value?.text_encoder) ? value.text_encoder : "";
  return {
    ...(adapters.length ? { video_adapters: adapters } : {}),
    ...(encoder ? { video_text_encoder: encoder } : {}),
  };
}

/**
 * LoRA chips and the text encoder select for the models a video renders with.
 * @param {Array<string>} models   generation model ids (a music video's singer model included)
 * @param {{adapters: Array<{id: string, strength?: number}>, text_encoder: string}} value
 * @param {function} onChange      called with the next value
 * @param {Array<object>} [rows]   model rows when the page already has them
 * @param {boolean} [encoder]      false leaves the text encoder out (a per-shot override)
 * @param {string} [title]         heading; none when empty
 */
const VideoLoraPanel = ({ models, value, onChange, rows, encoder = true, title, disabled = false, sx }) => {
  const { t } = useUiTranslation();
  const own = useVideoModelRows(!rows);
  const offered = useMemo(() => offeredFor(rows || own.rows, models), [rows, own.rows, models]);
  const selected = (value?.adapters || []).map((a) => a.id);
  const several = (models || []).filter(Boolean).length > 1;
  const toggle = (id, on) => {
    const cur = value?.adapters || [];
    onChange({ ...value, adapters: on ? [...cur, { id }] : cur.filter((a) => a.id !== id) });
  };
  return (
    <Box sx={{ display: "flex", flexDirection: "column", gap: 1, minWidth: 0, ...sx }} data-testid="video-lora-panel">
      {title && (
        <Typography variant="overline" sx={{ color: "text.secondary", lineHeight: 1.6, mb: -0.5 }}>
          {title}
        </Typography>
      )}
      {offered.adapters.length > 0 ? (
        <VideoAdapterChips
          adapters={offered.adapters}
          selected={selected}
          onToggle={toggle}
          disabled={disabled}
          tooltipFor={several ? (a) => t("videoGenerator.loras.appliesTo", { models: a.forModels.map(offered.names).join(", ") }) : undefined}
        />
      ) : (
        <Typography variant="caption" sx={{ color: "text.secondary" }}>
          {t("videoGenerator.loras.none", { models: (models || []).filter(Boolean).map(offered.names).join(", ") })}
        </Typography>
      )}
      {encoder && (
        <VideoTextEncoderSelect
          encoders={offered.encoders}
          value={value?.text_encoder || ""}
          disabled={disabled}
          onChange={(id) => onChange({ ...value, text_encoder: id })}
        />
      )}
    </Box>
  );
};

export default VideoLoraPanel;
