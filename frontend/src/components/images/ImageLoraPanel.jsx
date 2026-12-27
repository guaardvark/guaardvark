// "Image LoRAs for keyframes": the person's own image LoRAs for the keyframe
// and storyboard stills of a video. The rows and the family filter are the
// Image Gen page's (utils/imageLoras); the chips and strength field are the
// video LoRA panel's. Which family a still renders on comes from the server,
// the only place a cast pick's base model is known.

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { Box, Typography } from "@mui/material";
import { VideoAdapterChips } from "../videogen/VideoLoraPanel";
import { ShotLoraPopover } from "../videogen/ShotLoraButton";
import { imageLorasFor, usableImageLoras } from "../../utils/imageLoras";
import { triggerWordsOf } from "../../utils/loraTriggerWords";
import { togglePick, uniquePicks } from "../../utils/loraPicks";
import { useModelDownloadsStore, useModelsChanged } from "../../stores/useModelDownloadsStore";
import { useUiTranslation } from "../../i18n";

/**
 * Installed image LoRAs from GET /batch-image/models, reloaded when an image
 * model is installed or removed. `enabled` false loads nothing.
 * @returns {Array<object>}
 */
export function useImageLoraRows(enabled = true) {
  const [rows, setRows] = useState([]);
  const reload = useCallback(async () => {
    if (!enabled) return;
    try {
      const res = await fetch("/api/batch-image/models");
      const data = res.ok ? await res.json() : null;
      setRows(usableImageLoras(data?.data?.adapters));
    } catch {
      setRows([]);
    }
  }, [enabled]);
  useEffect(() => {
    reload();
  }, [reload]);
  useModelsChanged("image", reload);
  return rows;
}

/**
 * The LoRA families a still renders on (GET /batch-image/keyframe-lora-families).
 * `imageModel` asks for an Image Gen render of the cast instead of a keyframe.
 * @param {{keyframeModel?: string, imageModel?: string, subjectIds?: Array<number>, library?: boolean, enabled?: boolean}} ask
 * @returns {{families: Array<{id: string, label: string}>, reason: string|null}}
 */
export function useKeyframeLoraFamilies({ keyframeModel = "", imageModel, subjectIds, library = false, enabled = true }) {
  // `install` ({ model, message }) is set for an Image Gen render of a cast
  // whose base model is not installed on this machine.
  const [answer, setAnswer] = useState({ families: [], reason: null, install: null });
  const ids = (subjectIds || []).join(",");
  // Asked again after a model download ends: what was missing may be installed now.
  const downloads = useModelDownloadsStore((s) => (s.versions.image || 0) + (s.versions.video || 0));
  useEffect(() => {
    if (!enabled) return undefined;
    let current = true;
    const query = new URLSearchParams(library ? { library: "1" } : {
      ...(imageModel != null ? { image_model: imageModel } : { keyframe_model: keyframeModel }),
      subject_ids: ids,
    });
    fetch(`/api/batch-image/keyframe-lora-families?${query}`)
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (current) {
          setAnswer({ families: data?.data?.families || [], reason: data?.data?.reason || null, install: data?.data?.install || null });
        }
      })
      .catch(() => { if (current) setAnswer({ families: [], reason: null, install: null }); });
    return () => { current = false; };
  }, [keyframeModel, imageModel, ids, library, enabled, downloads]);
  return answer;
}

/** The picks a page saves: only LoRAs still offered for the families. */
export function imageLoraPayload(value, rows, families) {
  const offered = imageLorasFor(rows, (families || []).map((f) => f.id || f));
  return uniquePicks(value).filter((pick) => offered.some((row) => row.id === pick.id));
}

/**
 * @param {Array<{id: string, label: string}>} families  what the stills render on
 * @param {string|null} [reason]     why these stills take no image LoRAs
 * @param {Array<{id: string, strength?: number}>} value
 * @param {function} onChange        called with the next list
 * @param {Array<object>} [rows]     usable LoRA rows when the page already has them
 * @param {string} [title]           heading; none when empty
 */
const ImageLoraPanel = ({ families, reason, value, onChange, rows, title, disabled = false, sx }) => {
  const { t } = useUiTranslation();
  const own = useImageLoraRows(!rows);
  const familyIds = useMemo(() => (families || []).map((f) => f.id), [families]);
  const offered = useMemo(() => imageLorasFor(rows || own, familyIds), [rows, own, familyIds]);
  const picks = uniquePicks(value);
  const selected = picks.map((p) => p.id);
  const names = (families || []).map((f) => f.label).join(", ");
  const words = offered
    .filter((row) => selected.includes(row.id))
    .flatMap((row) => triggerWordsOf(row));
  return (
    <Box sx={{ display: "flex", flexDirection: "column", gap: 1, minWidth: 0, ...sx }} data-testid="image-lora-panel">
      {title && (
        <Typography variant="overline" sx={{ color: "text.secondary", lineHeight: 1.6, mb: -0.5 }}>
          {title}
        </Typography>
      )}
      {offered.length > 0 ? (
        <VideoAdapterChips
          adapters={offered}
          selected={selected}
          disabled={disabled}
          hint={t("imagesBatch.keyframeLoras.hint", { families: names })}
          tooltipFor={familyIds.length > 1
            ? (row) => t("videoGenerator.loras.appliesTo", {
              models: (families || []).filter((f) => (row.applies_to || []).includes(f.id)).map((f) => f.label).join(", "),
            })
            : undefined}
          onToggle={(id, on) => onChange(togglePick(picks, id, on))}
          strengths={Object.fromEntries(picks.map((p) => [p.id, p.strength ?? null]))}
          onStrength={(id, strength) => onChange(
            picks.map((p) => (p.id !== id ? p : strength == null ? { id } : { id, strength })),
          )}
        />
      ) : (
        <Typography variant="caption" sx={{ color: "text.secondary" }}>
          {reason || (names
            ? t("imagesBatch.keyframeLoras.none", { families: names })
            : t("imagesBatch.keyframeLoras.unknown"))}
        </Typography>
      )}
      {words.length > 0 && (
        <Typography variant="caption" sx={{ color: "text.secondary" }}>
          {t("imagesBatch.keyframeLoras.triggerWords", { words: words.join(", ") })}
        </Typography>
      )}
    </Box>
  );
};

/**
 * One cut's or shot's own image LoRAs for its still: a chip that says whether
 * it follows the video's list, opening the panel for that still's family.
 * @param {Array<{id: string, label: string}>} families
 * @param {Array<object>} rows               usable LoRA rows
 * @param {Array<{id: string}>|null} value   the cut's own list; null follows the video
 * @param {function} onChange                called with the next list, or null
 */
export const ShotImageLoraButton = ({ families, rows, value, onChange, disabled = false }) => {
  const { t } = useUiTranslation();
  const offered = imageLorasFor(rows, (families || []).map((f) => f.id)).length > 0;
  return (
    <ShotLoraPopover
      value={value}
      onChange={onChange}
      offered={offered}
      disabled={disabled}
      labels={{
        inherit: t("imagesBatch.keyframeLoras.shotInherit"),
        own: (count) => t("imagesBatch.keyframeLoras.shotOwn", { count }),
        hint: t("imagesBatch.keyframeLoras.shotHint"),
        reset: t("imagesBatch.keyframeLoras.shotReset"),
      }}
    >
      <ImageLoraPanel
        families={families}
        rows={rows}
        value={Array.isArray(value) ? value : []}
        onChange={onChange}
        disabled={disabled}
      />
    </ShotLoraPopover>
  );
};

export default ImageLoraPanel;
