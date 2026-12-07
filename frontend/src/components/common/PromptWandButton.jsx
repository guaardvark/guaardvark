// The prompt wand: a small button beside a prompt box that has the local chat
// model rewrite the text in place when the person asks, so what they see is
// what is sent. Generation never rewrites a prompt on its own.
//
// Click: rewrite. The arrow beside it opens directions ("More detail",
// "Shorter", ...) and a field for a typed change ("add rain"). "Variations"
// offers alternatives as a pick list under the box. Back and forward step
// through this box's versions (what was typed, then each rewrite) until the
// person types, which clears them.
//
// The page supplies `rewrite(prompts, { direction, instruction })`, which
// posts to its medium's endpoint and resolves to { prompts, changed } (plus
// `variations` for that direction). With `perLine` each non-empty line is its
// own prompt (bulk boxes); otherwise the whole text is one.

import React, { useEffect, useRef, useState } from "react";
import {
  Box,
  CircularProgress,
  Divider,
  IconButton,
  InputAdornment,
  ListItemText,
  Menu,
  MenuItem,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import {
  ArrowDropDown as MoreIcon,
  AutoFixHigh as WandIcon,
  Close as CloseIcon,
  Redo as ForwardIcon,
  Send as SendIcon,
  Undo as BackIcon,
} from "@mui/icons-material";
import { useUiTranslation } from "../../i18n";
import { formatUiError } from "../../utils/uiError";

export const WAND_DIRECTIONS = ["detail", "shorter", "cinematic", "variations"];

const splitPrompts = (text, perLine) =>
  perLine
    ? text.split("\n").map((line) => line.trim()).filter(Boolean)
    : [text.trim()].filter(Boolean);

// A line-per-prompt box needs each rewrite on one line.
const oneLine = (p) => String(p).replace(/\s+/g, " ").trim();

export default function PromptWandButton({
  value,
  getValue,
  onChange,
  rewrite,
  perLine = false,
  disabled = false,
  // The page has input of its own (music chips) to rewrite with an empty box.
  allowEmpty = false,
  directions = WAND_DIRECTIONS,
  // i18n key overrides for a medium whose words differ ({ cinematic: "...", rewrite: "..." }).
  labels = {},
}) {
  const { t } = useUiTranslation();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // { versions: [typed, rewrite1, ...], index }: the box's versions while it holds one of them.
  const [history, setHistory] = useState(null);
  // { base, takes }: alternatives for `base`, offered while the box still holds it.
  const [variations, setVariations] = useState(null);
  const [menuAnchor, setMenuAnchor] = useState(null);
  const [instruction, setInstruction] = useState("");
  const instructionRef = useRef(null);

  const text = typeof value === "string" ? value : "";
  const current = () => (getValue ? getValue() : text) || "";
  const label = (key) => t(labels[key] || `layoutCommon.promptWand.${key}`);

  // Typing (any text that is not the version shown) ends the history and the picks.
  useEffect(() => {
    if (history && text !== history.versions[history.index]) setHistory(null);
    if (variations && text !== variations.base) setVariations(null);
  }, [text, history, variations]);

  const inHistory = history !== null && text === history.versions[history.index];
  const promptCount = splitPrompts(text, perLine).length;

  const pushVersion = (original, next) => {
    const kept = inHistory && original === history.versions[history.index]
      ? history.versions.slice(0, history.index + 1)
      : [original];
    const versions = [...kept, next];
    setHistory({ versions, index: versions.length - 1 });
  };

  const run = async ({ direction = null, typed = "" } = {}) => {
    const original = current();
    const prompts = allowEmpty && !original.trim() ? [""] : splitPrompts(original, perLine);
    if (prompts.length === 0) return;
    setMenuAnchor(null);
    setBusy(true);
    setError("");
    setVariations(null);
    try {
      const result = await rewrite(prompts, { direction, instruction: typed || undefined });
      if (direction === "variations") {
        const takes = Array.isArray(result?.variations) ? result.variations.map((p) => String(p).trim()).filter(Boolean) : [];
        if (takes.length === 0) {
          setError(t("layoutCommon.promptWand.unchanged"));
          return;
        }
        setVariations({ base: original, takes: perLine ? takes.map(oneLine) : takes });
        return;
      }
      const out = Array.isArray(result?.prompts) && result.prompts.length === prompts.length ? result.prompts : null;
      if (!out || !result.changed) {
        setError(t("layoutCommon.promptWand.unchanged"));
        return;
      }
      const rewritten = perLine ? out.map(oneLine).join("\n") : String(out[0]).trim();
      pushVersion(original, rewritten);
      onChange(rewritten);
      if (typed) setInstruction("");
    } catch (err) {
      setError(t("layoutCommon.promptWand.failed", { error: formatUiError(err?.message || err) }));
    } finally {
      setBusy(false);
    }
  };

  const step = (delta) => {
    if (!history) return;
    // A box that commits on blur can hold typing the page has not seen yet.
    if (current() !== history.versions[history.index]) {
      setHistory(null);
      return;
    }
    const index = history.index + delta;
    if (index < 0 || index >= history.versions.length) return;
    setHistory({ ...history, index });
    setError("");
    onChange(history.versions[index]);
  };

  const pick = (take) => {
    const original = current();
    pushVersion(original, take);
    setVariations(null);
    onChange(take);
  };

  const submitInstruction = () => {
    const typed = instruction.trim();
    if (typed) run({ typed });
  };

  const off = busy || disabled || (!text.trim() && !allowEmpty);
  const position = inHistory ? { n: history.index + 1, count: history.versions.length } : null;

  return (
    <>
      <Box sx={{ display: "inline-flex", alignItems: "center", gap: 0.25, minWidth: 0 }}>
        {error && (
          <Typography variant="caption" color="error" noWrap title={error} sx={{ maxWidth: 220 }}>
            {error}
          </Typography>
        )}
        {inHistory && history.versions.length > 1 && !busy && (
          <>
            <Tooltip arrow title={t("layoutCommon.promptWand.back", position)}>
              <span>
                <IconButton size="small" onClick={() => step(-1)} disabled={history.index === 0}
                  aria-label={t("layoutCommon.promptWand.back", position)}>
                  <BackIcon fontSize="small" />
                </IconButton>
              </span>
            </Tooltip>
            <Tooltip arrow title={t("layoutCommon.promptWand.forward", position)}>
              <span>
                <IconButton size="small" onClick={() => step(1)} disabled={history.index === history.versions.length - 1}
                  aria-label={t("layoutCommon.promptWand.forward", position)}>
                  <ForwardIcon fontSize="small" />
                </IconButton>
              </span>
            </Tooltip>
          </>
        )}
        <Tooltip arrow title={busy ? t("layoutCommon.promptWand.rewriting") : label("rewrite")}>
          <span>
            <IconButton size="small" onClick={() => run()} disabled={off} aria-label={label("rewrite")} color="primary">
              {busy ? <CircularProgress size={16} /> : <WandIcon fontSize="small" />}
            </IconButton>
          </span>
        </Tooltip>
        <Tooltip arrow title={t("layoutCommon.promptWand.more")}>
          <span>
            <IconButton size="small" onClick={(e) => setMenuAnchor(e.currentTarget)} disabled={off}
              aria-label={t("layoutCommon.promptWand.more")} aria-haspopup="menu" sx={{ ml: -0.75, px: 0 }}>
              <MoreIcon fontSize="small" />
            </IconButton>
          </span>
        </Tooltip>
        <Menu
          anchorEl={menuAnchor}
          open={Boolean(menuAnchor)}
          onClose={() => setMenuAnchor(null)}
          // The instruction field takes the focus, so typing goes there and not to item search.
          autoFocus={false}
          disableAutoFocusItem
          slotProps={{ transition: { onEntered: () => instructionRef.current?.focus() } }}
          anchorOrigin={{ vertical: "bottom", horizontal: "right" }}
          transformOrigin={{ vertical: "top", horizontal: "right" }}
        >
          {directions.map((key) => {
            const oneAtATime = key === "variations" && promptCount > 1;
            return (
              <MenuItem key={key} dense disabled={oneAtATime} onClick={() => run({ direction: key })}>
                <ListItemText
                  primary={label(key)}
                  secondary={oneAtATime ? t("layoutCommon.promptWand.variationsOne") : label(`${key}Help`)}
                  slotProps={{ secondary: { variant: "caption" } }}
                />
              </MenuItem>
            );
          })}
          <Divider />
          <Box sx={{ px: 1.5, py: 0.5, width: 300 }} onKeyDown={(e) => e.stopPropagation()}>
            <TextField
              inputRef={instructionRef}
              size="small"
              fullWidth
              value={instruction}
              onChange={(e) => setInstruction(e.target.value.slice(0, 300))}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  submitInstruction();
                }
              }}
              placeholder={t("layoutCommon.promptWand.instructionPlaceholder")}
              slotProps={{
                htmlInput: { "aria-label": t("layoutCommon.promptWand.instruction") },
                input: {
                  endAdornment: (
                    <InputAdornment position="end">
                      <Tooltip arrow title={t("layoutCommon.promptWand.instructionSend")}>
                        <span>
                          <IconButton size="small" edge="end" onClick={submitInstruction} disabled={!instruction.trim()}
                            aria-label={t("layoutCommon.promptWand.instructionSend")}>
                            <SendIcon fontSize="small" />
                          </IconButton>
                        </span>
                      </Tooltip>
                    </InputAdornment>
                  ),
                },
              }}
            />
          </Box>
        </Menu>
      </Box>
      {/* A full-width row of its own in the wrapping tools row under the box. */}
      {variations && (
        <Box sx={{ flex: "1 1 100%", display: "flex", flexDirection: "column", gap: 0.5, minWidth: 0 }}>
          <Box sx={{ display: "flex", alignItems: "center" }}>
            <Typography variant="caption" sx={{ color: "text.secondary", flex: 1 }}>
              {t("layoutCommon.promptWand.pick")}
            </Typography>
            <Tooltip arrow title={t("layoutCommon.promptWand.pickClose")}>
              <IconButton size="small" onClick={() => setVariations(null)} aria-label={t("layoutCommon.promptWand.pickClose")}>
                <CloseIcon fontSize="small" />
              </IconButton>
            </Tooltip>
          </Box>
          {variations.takes.map((take, i) => (
            <Box
              key={i}
              component="button"
              type="button"
              onClick={() => pick(take)}
              title={take}
              sx={{
                textAlign: "left",
                font: "inherit",
                color: "text.primary",
                bgcolor: "action.hover",
                border: 1,
                borderColor: "divider",
                borderRadius: 1,
                px: 1,
                py: 0.5,
                cursor: "pointer",
                "&:hover, &:focus-visible": { borderColor: "primary.main" },
              }}
            >
              <Typography variant="caption" sx={{ display: "-webkit-box", WebkitLineClamp: 3, WebkitBoxOrient: "vertical", overflow: "hidden" }}>
                {take}
              </Typography>
            </Box>
          ))}
        </Box>
      )}
    </>
  );
}
