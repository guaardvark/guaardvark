// frontend/src/components/modals/OllamaLookupDialog.jsx
// Find a model in Ollama's online library before installing it: a name is
// looked up (its tags, sizes and which fit this machine, with one recommended),
// words are searched. Opened from Manage Chat Models; ollama.com is asked only
// when the person searches. Install is offered only for a tag the lookup found
// and goes through the dialog's caller, which uses the usual pull.
import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  List,
  ListItemButton,
  ListItemText,
  Radio,
  TextField,
  Typography,
} from "@mui/material";
import CloudDownloadIcon from "@mui/icons-material/CloudDownload";
import MemoryIcon from "@mui/icons-material/Memory";
import axios from "axios";

import { ActionButton } from "../settings/ui";
import { formatNumber, useUiTranslation } from "../../i18n";
import { offerNetworkAccess } from "../../api/networkAccess";

const gbLabel = (gb) => `${Number((gb || 0).toFixed(1))} GB`;

const errorText = (err, fallback) => {
  const reason = err?.response?.data?.error;
  return (typeof reason === "string" ? reason : reason?.message) || err?.message || fallback;
};

// Words are searched; a single name or link is looked up.
const isPhrase = (text) => /\s/.test(text) && !/^ollama\s+(run|pull)\s+\S+$/i.test(text);

// The tag to start with: the one typed, else the recommended one.
const startTag = (lookup) => {
  const tags = lookup?.tags || [];
  const typed = tags.find((tag) => tag.tag === lookup?.requested_tag && tag.fit !== "not_here");
  if (typed) return typed.tag;
  return tags.some((tag) => tag.tag === lookup?.suggested_tag) ? lookup.suggested_tag : null;
};

const FIT_COLORS = { gpu: "success", split: "warning", cpu: "default", too_big: "error", not_here: "default" };

const OllamaLookupDialog = ({ open, query, onClose, onInstall, installDisabled = false }) => {
  const { t } = useUiTranslation();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [results, setResults] = useState(null);
  const [lookup, setLookup] = useState(null);
  const [selected, setSelected] = useState(null);
  const [showAll, setShowAll] = useState(false);
  // Answers that arrive after a newer request started are dropped.
  const requestRef = useRef(0);

  const runSearch = useCallback(async (q, request) => {
    const res = await axios.post("/api/ollama-models/search", { q });
    if (request !== requestRef.current) return;
    setResults(res.data?.data?.results || []);
  }, []);

  const run = useCallback(
    async (input) => {
      const value = (input || "").trim();
      if (!value) return;
      const request = ++requestRef.current;
      setBusy(true);
      setError(null);
      setLookup(null);
      setSelected(null);
      setShowAll(false);
      try {
        if (isPhrase(value)) {
          setResults(null);
          await runSearch(value, request);
          return;
        }
        const res = await axios.post("/api/ollama-models/lookup", { ref: value });
        if (request !== requestRef.current) return;
        const found = res.data?.data || null;
        setLookup(found);
        setSelected(startTag(found));
        if (found && !found.exists) {
          // Not in the library: show what ollama.com has under similar names.
          setResults(null);
          await runSearch(found.name, request);
        }
      } catch (err) {
        if (request !== requestRef.current) return;
        if (offerNetworkAccess(err, () => run(value))) return;
        setError(errorText(err, t("models.ollamaModels.lookup.failed")));
      } finally {
        if (request === requestRef.current) setBusy(false);
      }
    },
    [runSearch, t],
  );

  useEffect(() => {
    if (open) {
      setText(query || "");
      setResults(null);
      run(query || "");
    } else {
      requestRef.current += 1;
      setText("");
      setBusy(false);
      setError(null);
      setResults(null);
      setLookup(null);
      setSelected(null);
    }
  }, [open, query, run]);

  const machine = lookup?.machine || {};
  const cardGb = machine.total_vram_mb > 0 ? Math.round(machine.total_vram_mb / 1024) : 0;
  const tags = lookup?.exists ? lookup.tags || [] : [];
  const mainTags = tags.filter((tag) => tag.main);
  const shownTags = showAll || !mainTags.length ? tags : mainTags;
  const chosen = tags.find((tag) => tag.tag === selected) || null;
  // The typed tag: missing from the library, or there but not runnable here.
  const requestedEntry = lookup?.requested_tag ? tags.find((tag) => tag.tag === lookup.requested_tag) : null;
  const missingTag = Boolean(lookup?.exists && lookup.requested_tag && !requestedEntry);
  const requestedNotHere = requestedEntry?.fit === "not_here" ? requestedEntry : null;
  const chosenRefused = chosen && chosen.tag === lookup?.install_tag && lookup?.install_tag_exists === false;
  const canInstall = Boolean(lookup?.exists && chosen && chosen.fit !== "not_here" && !chosenRefused && !installDisabled);

  const fitLabel = (tag) => {
    if (tag.fit === "not_here") {
      return t(tag.not_here === "cloud" ? "models.ollamaModels.lookup.fit.cloud" : "models.ollamaModels.lookup.fit.macOnly");
    }
    if (tag.fit === "gpu") return t("models.ollamaModels.lookup.fit.fits");
    if (tag.fit === "split" || tag.fit === "cpu") return t("models.ollamaModels.lookup.fit.tight");
    if (tag.fit === "too_big") return t("models.ollamaModels.lookup.fit.tooBig");
    return null;
  };

  const fitTitle = (tag) => {
    if (tag.fit === "not_here") {
      return t(tag.not_here === "cloud" ? "models.ollamaModels.lookup.fit.cloudTitle" : "models.ollamaModels.lookup.fit.macOnlyTitle");
    }
    if (tag.fit === "split") return t("models.ollamaModels.fit.split", { card: cardGb });
    if (tag.fit === "too_big") return t("models.ollamaModels.fit.tooBig", { ram: gbLabel(machine.total_ram_gb) });
    if (tag.fit === "cpu") return t("models.ollamaModels.fit.cpu", { ram: gbLabel(machine.total_ram_gb) });
    return t("models.ollamaModels.fit.gpu", { card: cardGb });
  };

  const install = () => {
    if (!canInstall) return;
    onInstall?.(chosen);
    onClose?.();
  };

  const capabilityChips = (capabilities) =>
    (capabilities || []).map((cap) => (
      <Chip key={cap} label={cap} size="small" variant="outlined" sx={{ height: 20, fontSize: "0.65rem" }} />
    ));

  const renderTag = (tag) => {
    const off = tag.fit === "not_here";
    const label = fitLabel(tag);
    return (
      <ListItemButton
        key={tag.tag}
        divider
        dense
        selected={tag.tag === selected}
        disabled={off}
        onClick={() => setSelected(tag.tag)}
        sx={{ alignItems: "center", gap: 1 }}
      >
        <Radio
          size="small"
          checked={tag.tag === selected}
          disabled={off}
          tabIndex={-1}
          slotProps={{ input: { "aria-label": tag.tag } }}
          sx={{ p: 0.5 }}
        />
        <ListItemText
          primary={
            <Box sx={{ display: "flex", alignItems: "center", gap: 0.75, flexWrap: "wrap" }}>
              <Typography variant="body2" sx={{ fontFamily: "monospace", fontWeight: 500 }}>
                {tag.tag}
              </Typography>
              {tag.size_gb > 0 && <Chip label={gbLabel(tag.size_gb)} size="small" variant="outlined" />}
              {tag.need_gb > 0 && (
                <Chip
                  icon={<MemoryIcon />}
                  label={t("models.ollamaModels.needs", { size: gbLabel(tag.need_gb) })}
                  size="small"
                  variant="outlined"
                />
              )}
              {label && (
                <Chip label={label} title={fitTitle(tag)} size="small" color={FIT_COLORS[tag.fit] || "default"} variant="outlined" />
              )}
              {tag.context && (
                <Chip
                  label={t("models.ollamaModels.context", { size: tag.context })}
                  size="small"
                  variant="outlined"
                  sx={{ height: 20, fontSize: "0.65rem" }}
                />
              )}
              {tag.tag === lookup?.suggested_tag && (
                <Chip label={t("models.ollamaModels.lookup.recommended")} size="small" color="primary" sx={{ height: 20, fontSize: "0.65rem" }} />
              )}
            </Box>
          }
          secondary={tag.updated ? t("models.ollamaModels.lookup.updated", { when: tag.updated }) : null}
        />
      </ListItemButton>
    );
  };

  const renderResult = (result) => (
    <ListItemButton
      key={result.name}
      divider
      onClick={() => {
        setText(result.name);
        run(result.name);
      }}
      sx={{ alignItems: "flex-start" }}
    >
      <ListItemText
        primary={
          <Box sx={{ display: "flex", alignItems: "center", gap: 0.75, flexWrap: "wrap" }}>
            <Typography variant="body2" sx={{ fontFamily: "monospace", fontWeight: 500 }}>
              {result.name}
            </Typography>
            {capabilityChips(result.capabilities)}
          </Box>
        }
        secondary={
          <>
            {result.description}
            <Typography component="span" variant="caption" sx={{ display: "block", color: "text.secondary" }}>
              {[
                result.pulls != null ? t("models.ollamaModels.lookup.downloads", { count: result.pulls, number: formatNumber(result.pulls, { notation: "compact" }) }) : null,
                result.tags_count != null ? t("models.ollamaModels.lookup.tagsCount", { count: result.tags_count }) : null,
                (result.sizes || []).join(", ") || null,
              ]
                .filter(Boolean)
                .join(" · ")}
            </Typography>
          </>
        }
      />
    </ListItemButton>
  );

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth>
      <DialogTitle>{t("models.ollamaModels.lookup.title")}</DialogTitle>
      <DialogContent dividers>
        <Box sx={{ display: "flex", gap: 1, alignItems: "flex-start", mb: 2 }}>
          <TextField
            size="small"
            fullWidth
            label={t("models.ollamaModels.lookup.field")}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                run(text);
              }
            }}
            slotProps={{ htmlInput: { maxLength: 300, spellCheck: false, "data-testid": "ollama-lookup-field" } }}
          />
          <ActionButton onClick={() => run(text)} loading={busy} disabled={!text.trim()} sx={{ mt: 0.5 }}>
            {t("models.ollamaModels.custom.search")}
          </ActionButton>
        </Box>

        {busy && !lookup && !results && (
          <Box sx={{ display: "flex", justifyContent: "center", p: 3 }}>
            <CircularProgress />
          </Box>
        )}
        {error && (
          <Typography color="error" role="alert" sx={{ mb: 2 }}>
            {error}
          </Typography>
        )}

        {lookup && !lookup.exists && (
          <Typography variant="body2" role="status" sx={{ mb: 1.5, color: "warning.main" }}>
            {t("models.ollamaModels.lookup.notFound", { name: lookup.name })}
          </Typography>
        )}

        {lookup?.exists && (
          <Box sx={{ mb: 2 }}>
            <Box sx={{ display: "flex", alignItems: "center", gap: 0.75, flexWrap: "wrap", mb: 0.5 }}>
              <Typography variant="subtitle1" sx={{ fontFamily: "monospace", fontWeight: 600 }}>
                {lookup.name}
              </Typography>
              {capabilityChips(lookup.capabilities)}
              {lookup.license && <Chip label={lookup.license} size="small" variant="outlined" sx={{ height: 20, fontSize: "0.65rem" }} />}
            </Box>
            {lookup.description && (
              <Typography variant="body2" sx={{ color: "text.secondary", mb: 1 }}>
                {lookup.description}
              </Typography>
            )}
            <Typography variant="body2" role="status" sx={{ mb: 1 }}>
              {lookup.suggested_tag
                ? t("models.ollamaModels.lookup.found", { count: tags.length, name: lookup.name, tag: lookup.suggested_tag })
                : t(
                    tags.some((tag) => tag.size_gb > 0)
                      ? "models.ollamaModels.lookup.foundNoPick"
                      : "models.ollamaModels.lookup.foundNoSizes",
                    { count: tags.length, name: lookup.name },
                  )}
            </Typography>
            {missingTag && (
              <Typography variant="body2" sx={{ mb: 1, color: "warning.main" }}>
                {t("models.ollamaModels.lookup.noSuchTag", { name: lookup.name, tag: lookup.requested_tag })}
              </Typography>
            )}
            {requestedNotHere && (
              <Typography variant="body2" sx={{ mb: 1, color: "warning.main" }}>
                {t(
                  requestedNotHere.not_here === "cloud"
                    ? "models.ollamaModels.lookup.requestedCloud"
                    : "models.ollamaModels.lookup.requestedMacOnly",
                  { name: requestedNotHere.name },
                )}
              </Typography>
            )}
            <List dense disablePadding sx={{ maxHeight: 360, overflowY: "auto", border: 1, borderColor: "divider", borderRadius: 1 }}>
              {shownTags.map(renderTag)}
            </List>
            {mainTags.length > 0 && mainTags.length < tags.length && (
              <ActionButton kind="link" onClick={() => setShowAll((v) => !v)} sx={{ mt: 0.5 }}>
                {showAll ? t("models.ollamaModels.lookup.showMain") : t("models.ollamaModels.lookup.showAll", { count: tags.length })}
              </ActionButton>
            )}
          </Box>
        )}

        {results && (
          <>
            <Typography variant="overline" sx={{ color: "text.secondary", display: "block" }}>
              {lookup && !lookup.exists ? t("models.ollamaModels.lookup.similar") : t("models.ollamaModels.lookup.results")}
            </Typography>
            {results.length ? (
              <List dense disablePadding>
                {results.map(renderResult)}
              </List>
            ) : (
              <Typography variant="body2" sx={{ color: "text.secondary" }}>
                {t("models.ollamaModels.lookup.noResults")}
              </Typography>
            )}
          </>
        )}
      </DialogContent>
      <DialogActions>
        <Typography variant="caption" sx={{ mr: "auto", pl: 1, color: "text.secondary" }}>
          {t("models.ollamaModels.lookup.source")}
        </Typography>
        <Button onClick={onClose}>{t("dialogs.shared.close")}</Button>
        <Button variant="outlined" startIcon={<CloudDownloadIcon />} onClick={install} disabled={!canInstall}>
          {chosen && lookup?.exists
            ? t("models.ollamaModels.lookup.install", { name: chosen.name })
            : t("dialogs.shared.install")}
        </Button>
      </DialogActions>
    </Dialog>
  );
};

export default OllamaLookupDialog;
