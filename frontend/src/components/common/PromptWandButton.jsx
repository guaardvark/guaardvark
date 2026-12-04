// The prompt wand: a small button beside a prompt box that has the local chat
// model rewrite the text in place, the way generation would rewrite it, so
// the person sees the result, edits it, or undoes back to what they typed.
//
// The page supplies `rewrite(prompts)`, which posts to its medium's endpoint
// and resolves to { prompts, changed }. With `perLine` each non-empty line is
// its own prompt (bulk boxes); otherwise the whole text is one.

import React, { useState } from "react";
import { Box, CircularProgress, IconButton, Tooltip, Typography } from "@mui/material";
import { AutoFixHigh as WandIcon, Undo as UndoIcon } from "@mui/icons-material";
import { useUiTranslation } from "../../i18n";
import { formatUiError } from "../../utils/uiError";

export default function PromptWandButton({ value, getValue, onChange, rewrite, perLine = false, disabled = false }) {
  const { t } = useUiTranslation();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // { original, rewritten }: Undo is offered while the box still holds the rewrite.
  const [undo, setUndo] = useState(null);

  const text = typeof value === "string" ? value : "";
  const canUndo = undo !== null && text === undo.rewritten;

  const run = async () => {
    const original = (getValue ? getValue() : text) || "";
    const prompts = perLine
      ? original.split("\n").map((line) => line.trim()).filter(Boolean)
      : [original.trim()].filter(Boolean);
    if (prompts.length === 0) return;
    setBusy(true);
    setError("");
    try {
      const result = await rewrite(prompts);
      const out = Array.isArray(result?.prompts) && result.prompts.length === prompts.length ? result.prompts : null;
      if (!out || !result.changed) {
        setError(t("layoutCommon.promptWand.unchanged"));
        return;
      }
      // A line-per-prompt box needs each rewrite on one line.
      const rewritten = perLine
        ? out.map((p) => String(p).replace(/\s+/g, " ").trim()).join("\n")
        : String(out[0]).trim();
      onChange(rewritten);
      setUndo({ original, rewritten });
    } catch (err) {
      setError(t("layoutCommon.promptWand.failed", { error: formatUiError(err?.message || err) }));
    } finally {
      setBusy(false);
    }
  };

  const restore = () => {
    if (!undo) return;
    onChange(undo.original);
    setUndo(null);
    setError("");
  };

  return (
    <Box sx={{ display: "inline-flex", alignItems: "center", gap: 0.25, minWidth: 0 }}>
      {error && (
        <Typography variant="caption" color="error" noWrap title={error} sx={{ maxWidth: 220 }}>
          {error}
        </Typography>
      )}
      {canUndo && !busy && (
        <Tooltip arrow title={t("layoutCommon.promptWand.undo")}>
          <IconButton size="small" onClick={restore} aria-label={t("layoutCommon.promptWand.undo")}>
            <UndoIcon fontSize="small" />
          </IconButton>
        </Tooltip>
      )}
      <Tooltip arrow title={busy ? t("layoutCommon.promptWand.rewriting") : t("layoutCommon.promptWand.rewrite")}>
        <span>
          <IconButton
            size="small"
            onClick={run}
            disabled={busy || disabled || !text.trim()}
            aria-label={t("layoutCommon.promptWand.rewrite")}
            color="primary"
          >
            {busy ? <CircularProgress size={16} /> : <WandIcon fontSize="small" />}
          </IconButton>
        </span>
      </Tooltip>
    </Box>
  );
}
