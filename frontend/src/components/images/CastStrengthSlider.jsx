import React, { useEffect, useState } from "react";
import { Box, Button, Slider, Tooltip, Typography } from "@mui/material";
import { InfoOutlined } from "@mui/icons-material";
import { useUiTranslation } from "../../i18n";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";

/**
 * The Cast LoRA strength of this render, shown while a Cast member is picked.
 *
 * It starts at the Settings value for the member's LoRA family (shared out
 * when several members stack), as the backend works it out. ``value`` is null
 * until the slider is moved: the request then sends no strength and the
 * Settings value applies, as before. "Settings value" goes back to that.
 */
export default function CastStrengthSlider({ subjectIds, model, value, onChange }) {
  const { t } = useUiTranslation();
  const [start, setStart] = useState(null);
  const [range, setRange] = useState({ min: 0, max: 1.5 });
  const key = (subjectIds || []).join(",");

  useEffect(() => {
    if (!key) return undefined;
    let live = true;
    const qs = new URLSearchParams({ subject_ids: key, model: model || "auto" });
    fetch(`${API_BASE}/batch-image/cast-lora-strength?${qs}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((body) => {
        const data = body?.data || body || {};
        if (!live) return;
        setStart(typeof data.strength === "number" ? data.strength : null);
        if (typeof data.min === "number" && typeof data.max === "number") setRange({ min: data.min, max: data.max });
      })
      .catch(() => live && setStart(null));
    return () => { live = false; };
  }, [key, model]);

  if (!key) return null;
  const shown = value ?? start;
  if (shown == null) return null;

  return (
    <Box sx={{ display: "flex", alignItems: "center", gap: 1.5, px: 0.5 }}>
      <Typography variant="caption" sx={{ color: "text.secondary", whiteSpace: "nowrap" }}>
        {t("imagesBatch.cast.strength")}
      </Typography>
      <Slider
        size="small"
        min={range.min}
        max={range.max}
        step={0.05}
        value={shown}
        onChange={(_, v) => onChange(Math.round(v * 100) / 100)}
        valueLabelDisplay="auto"
        aria-label={t("imagesBatch.cast.strength")}
        sx={{ flex: 1, minWidth: 80 }}
      />
      <Typography variant="body2" sx={{ minWidth: 32, textAlign: "right" }}>{shown.toFixed(2)}</Typography>
      {value != null && start != null && value !== start && (
        <Button size="small" onClick={() => onChange(null)} sx={{ textTransform: "none", whiteSpace: "nowrap" }}>
          {t("imagesBatch.cast.strengthReset", { value: start.toFixed(2) })}
        </Button>
      )}
      <Tooltip title={t("imagesBatch.cast.strengthHelp")} arrow>
        <InfoOutlined fontSize="small" sx={{ color: "text.secondary" }} />
      </Tooltip>
    </Box>
  );
}
