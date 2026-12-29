// frontend/src/components/videogen/BridgeClipsDialog.jsx
//
// Make the footage between two library videos: pick clip A and clip B, a
// size, and optionally say what happens between them. Shows the render's
// progress with Stop, then the joined video. A bridge that is still rendering
// when the dialog is opened again is picked back up. The person's LoRAs and
// text encoder for the bridge's video model are offered as on the Video page.

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Alert,
  Box,
  Button,
  Checkbox,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  LinearProgress,
  Link,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
} from "@mui/material";
import MediaPickerDialog from "../common/MediaPickerDialog";
import PromptWandButton from "../common/PromptWandButton";
import VideoLoraPanel, { loraChoicePayload, offeredFor, useVideoModelRows } from "./VideoLoraPanel";
import {
  bridgeFileUrl,
  createBridge,
  deleteBridge,
  getBridge,
  listBridges,
  probeBridgeClip,
  stopBridge,
  writeBridgePrompt,
} from "../../api/clipBridgeService";
import { offerComfyInstall } from "../../api/pluginsService";
import { useUiTranslation } from "../../i18n";

const SIZE_ORDER = ["quick", "draft", "full"];
const POLL_MS = 2500;

const clock = (seconds) => {
  const s = Math.max(0, Math.round(seconds || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};

const errorText = (e) => e?.response?.data?.error || e?.message || String(e);

const ClipSlot = ({ label, help, clip, disabled, onChoose, t }) => (
  <Box sx={{ flex: 1, minWidth: 0, border: 1, borderColor: "divider", borderRadius: 1, p: 1.25 }}>
    <Typography variant="subtitle2">{label}</Typography>
    <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 0.75 }}>{help}</Typography>
    {clip ? (
      <Box sx={{ display: "flex", alignItems: "center", gap: 1, minWidth: 0 }}>
        <Box sx={{ minWidth: 0, flex: 1 }}>
          <Typography variant="body2" noWrap title={clip.name}>{clip.name}</Typography>
          {clip.width ? (
            <Typography variant="caption" color="text.secondary">
              {t("clipBridge.clipFacts", { width: clip.width, height: clip.height, seconds: Number(clip.duration_s).toFixed(1) })}
            </Typography>
          ) : null}
        </Box>
        <Button size="small" disabled={disabled} onClick={onChoose} sx={{ textTransform: "none" }}>{t("clipBridge.change")}</Button>
      </Box>
    ) : (
      <Button size="small" variant="outlined" disabled={disabled} onClick={onChoose} sx={{ textTransform: "none" }}>
        {t("clipBridge.choose")}
      </Button>
    )}
  </Box>
);

const BridgeClipsDialog = ({ open, onClose }) => {
  const { t } = useUiTranslation();
  const [choices, setChoices] = useState(null);
  const [recent, setRecent] = useState([]);
  const [clipA, setClipA] = useState(null);
  const [clipB, setClipB] = useState(null);
  const [prompt, setPrompt] = useState("");
  const [size, setSize] = useState("quick");
  const [evenTone, setEvenTone] = useState(false);
  const [loraChoice, setLoraChoice] = useState({ adapters: [], text_encoder: "" });
  const { rows: videoModelRows } = useVideoModelRows(open);
  const loraModels = useMemo(() => (choices?.model ? [choices.model] : []), [choices?.model]);
  const [pickerFor, setPickerFor] = useState(null);
  const [bridge, setBridge] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const videoRef = useRef(null);

  const refresh = useCallback(async () => {
    const data = await listBridges();
    setChoices(data.choices || null);
    setRecent((data.bridges || []).filter((b) => b.status === "done").slice(0, 6));
    return data;
  }, []);

  useEffect(() => {
    if (!open) return;
    setError("");
    refresh()
      .then((data) => {
        const running = (data.bridges || []).find((b) => b.status === "running");
        if (running) setBridge(running);
      })
      .catch(() => setError(t("clipBridge.loadFailed")));
  }, [open, refresh, t]);

  const running = bridge?.status === "running";
  const bridgeId = bridge?.id;

  useEffect(() => {
    if (!open || !running || !bridgeId) return undefined;
    const timer = setInterval(async () => {
      try {
        const next = await getBridge(bridgeId);
        setBridge(next);
        if (next.status !== "running") refresh().catch(() => {});
      } catch (e) {
        setError(errorText(e));
      }
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [open, running, bridgeId, refresh]);

  const sizes = clipA?.sizes || {};
  const offered = SIZE_ORDER.filter((name) => sizes[name]);
  const chosen = sizes[size] ? size : offered[0];
  const picked = chosen ? sizes[chosen] : null;

  const pick = async (which, doc) => {
    setError("");
    try {
      const facts = await probeBridgeClip(doc.id);
      const clip = { ...facts, id: doc.id, name: facts.name || doc.filename };
      if (which === "a") setClipA(clip);
      else setClipB(clip);
    } catch (e) {
      setError(errorText(e));
    }
  };

  const make = async () => {
    setBusy(true);
    setError("");
    try {
      setBridge(await createBridge({
        clipA: clipA.id, clipB: clipB.id, prompt: prompt.trim(), size: chosen, evenTone,
        loras: loraChoicePayload(loraChoice, offeredFor(videoModelRows, loraModels)),
      }));
    } catch (e) {
      // ComfyUI is not on this machine: install it here, then make the same bridge.
      if (!offerComfyInstall(e, make)) setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const stop = async () => {
    setBusy(true);
    try {
      setBridge(await stopBridge(bridge.id));
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!window.confirm(t("clipBridge.deleteConfirm"))) return;
    try {
      await deleteBridge(bridge.id);
      setBridge(null);
      await refresh();
    } catch (e) {
      setError(errorText(e));
    }
  };

  const beat = bridge?.heartbeat;
  const estimateS = bridge?.estimate?.seconds;
  const phase = t(`clipBridge.phase.${beat?.phase || "queued"}`, { defaultValue: t("clipBridge.phase.sampling") });
  const marks = bridge?.marks || [];
  const joinRows = (bridge?.report?.rows || []).filter((r) => typeof r.ratio === "number");
  const worst = joinRows.reduce((top, r) => (top == null || r.ratio > top.ratio ? r : top), null);
  const showForm = !bridge || bridge.status === "stopped" || bridge.status === "failed";

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth>
      <DialogTitle>{t("clipBridge.title")}</DialogTitle>
      <DialogContent dividers>
        {error ? <Alert severity="error" sx={{ mb: 1.5 }} onClose={() => setError("")}>{error}</Alert> : null}
        {bridge?.status === "failed" ? (
          <Alert severity="error" sx={{ mb: 1.5 }}>{t("clipBridge.failed", { error: bridge.error })}</Alert>
        ) : null}
        {bridge?.status === "stopped" ? <Alert severity="info" sx={{ mb: 1.5 }}>{t("clipBridge.stopped")}</Alert> : null}

        {showForm ? (
          <Box>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
              {t("clipBridge.intro", { seconds: choices?.seconds ?? 5 })}
            </Typography>
            <Box sx={{ display: "flex", gap: 1.5, mb: 1.5, flexWrap: "wrap" }}>
              <ClipSlot label={t("clipBridge.clipA")} help={t("clipBridge.clipAHelp")} clip={clipA} disabled={busy} onChoose={() => setPickerFor("a")} t={t} />
              <ClipSlot label={t("clipBridge.clipB")} help={t("clipBridge.clipBHelp")} clip={clipB} disabled={busy} onChoose={() => setPickerFor("b")} t={t} />
            </Box>
            <TextField
              fullWidth
              multiline
              minRows={2}
              size="small"
              label={t("clipBridge.prompt")}
              helperText={t("clipBridge.promptHelp")}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              sx={{ mb: 0.5 }}
            />
            {/* /clip-bridge/write: the chat model writes the box from the
                person's words and the two end pictures, and code holds the
                rules the bridge tests found; the render sends the box as it is. */}
            <Box sx={{ display: "flex", justifyContent: "flex-end", minHeight: 30, mb: 1 }}>
              {clipA && clipB ? (
                <PromptWandButton
                  value={prompt}
                  onChange={setPrompt}
                  allowEmpty
                  disabled={busy || running}
                  directions={["shorter", "variations"]}
                  labels={{ rewrite: "clipBridge.wand" }}
                  rewrite={(prompts, opts) => writeBridgePrompt({ clipA: clipA.id, clipB: clipB.id }, prompts, opts)}
                />
              ) : null}
            </Box>
            {clipA && offered.length ? (
              <Box>
                <Box sx={{ display: "flex", alignItems: "center", gap: 1.5, flexWrap: "wrap" }}>
                  <Typography variant="body2">{t("clipBridge.size.label")}</Typography>
                  <ToggleButtonGroup exclusive size="small" value={chosen} onChange={(_, v) => v && setSize(v)}>
                    {offered.map((name) => (
                      <ToggleButton key={name} value={name} sx={{ textTransform: "none", py: 0.25 }}>
                        {t(`clipBridge.size.${name}`)}
                      </ToggleButton>
                    ))}
                  </ToggleButtonGroup>
                  {picked?.estimate ? (
                    <Typography variant="body2" color="text.secondary">
                      {t(picked.estimate.measured ? "clipBridge.estimate" : "clipBridge.estimateScaled", { time: clock(picked.estimate.seconds) })}
                    </Typography>
                  ) : null}
                </Box>
                <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 0.75 }}>
                  {t("clipBridge.size.help", { width: picked.width, height: picked.height, fps: choices?.fps ?? 16 })}{" "}
                  {t("clipBridge.shapeNote", { ratio: clipA.ratio })}
                </Typography>
                <FormControlLabel
                  sx={{ mt: 0.5 }}
                  control={<Checkbox size="small" checked={evenTone} disabled={busy} onChange={(e) => setEvenTone(e.target.checked)} />}
                  label={<Typography variant="body2">{t("clipBridge.evenTone")}</Typography>}
                />
                <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
                  {t("clipBridge.evenToneHelp")}
                </Typography>
                {loraModels.length ? (
                  <VideoLoraPanel
                    models={loraModels}
                    rows={videoModelRows}
                    value={loraChoice}
                    onChange={setLoraChoice}
                    disabled={busy}
                    title={t("videoGenerator.loras.title")}
                    sx={{ mt: 1.5 }}
                  />
                ) : null}
              </Box>
            ) : null}
            {recent.length ? (
              <Box sx={{ mt: 2 }}>
                <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 0.5 }}>{t("clipBridge.recent")}</Typography>
                <Box sx={{ display: "flex", gap: 0.75, flexWrap: "wrap" }}>
                  {recent.map((b) => (
                    <Chip
                      key={b.id}
                      size="small"
                      variant="outlined"
                      label={t("clipBridge.recentItem", { a: b.a?.name, b: b.b?.name })}
                      onClick={() => setBridge(b)}
                      sx={{ maxWidth: 320 }}
                    />
                  ))}
                </Box>
              </Box>
            ) : null}
          </Box>
        ) : null}

        {running ? (
          <Box sx={{ py: 2 }}>
            <Typography variant="body2" sx={{ mb: 1 }}>
              {t("clipBridge.recentItem", { a: bridge.a?.name, b: bridge.b?.name })}
            </Typography>
            <LinearProgress
              variant={estimateS && beat?.phase === "sampling" ? "determinate" : "indeterminate"}
              value={estimateS ? Math.min(100, ((beat?.elapsed_s || 0) / estimateS) * 100) : undefined}
            />
            <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
              {estimateS
                ? t("clipBridge.progressOf", { phase, elapsed: clock(beat?.elapsed_s), estimate: clock(estimateS) })
                : t("clipBridge.progress", { phase, elapsed: clock(beat?.elapsed_s) })}
            </Typography>
          </Box>
        ) : null}

        {bridge?.status === "done" ? (
          <Box>
            <Box
              component="video"
              ref={videoRef}
              key={bridge.joined_url}
              src={bridgeFileUrl(bridge.joined_url)}
              controls
              loop
              muted
              autoPlay
              playsInline
              sx={{ width: "100%", maxHeight: "52vh", bgcolor: "black", borderRadius: 1, display: "block" }}
            />
            <Typography variant="body2" sx={{ mt: 1 }}>
              {t("clipBridge.done", { start: bridge.bridge_starts_s })}{" "}
              {worst ? t(worst.flagged ? "clipBridge.joinsFlagged" : "clipBridge.joins", { ratio: worst.ratio.toFixed(2) }) : ""}
            </Typography>
            <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 0.5 }}>
              {t("clipBridge.filed")}
            </Typography>
            <Box sx={{ display: "flex", gap: 2, mt: 1, flexWrap: "wrap", alignItems: "center" }}>
              <Button
                size="small"
                variant="outlined"
                sx={{ textTransform: "none" }}
                onClick={() => {
                  const v = videoRef.current;
                  if (!v || !marks.length) return;
                  v.currentTime = Math.max(0, bridge.bridge_starts_s - 1);
                  v.play().catch(() => {});
                }}
              >
                {t("clipBridge.jumpTo")}
              </Button>
              <Link href={bridgeFileUrl(bridge.joined_url)} download underline="hover" variant="body2">{t("clipBridge.joined")}</Link>
              <Link href={bridgeFileUrl(bridge.bridge_url)} download underline="hover" variant="body2">{t("clipBridge.bridgeOnly")}</Link>
            </Box>
          </Box>
        ) : null}
      </DialogContent>
      <DialogActions>
        {bridge?.status === "done" ? (
          <>
            <Button color="error" onClick={remove} sx={{ textTransform: "none", mr: "auto" }}>{t("clipBridge.delete")}</Button>
            <Button onClick={() => setBridge(null)} sx={{ textTransform: "none" }}>{t("clipBridge.makeAnother")}</Button>
          </>
        ) : null}
        {running ? (
          <Button color="warning" variant="outlined" disabled={busy} onClick={stop} sx={{ textTransform: "none" }}>{t("clipBridge.stop")}</Button>
        ) : null}
        <Button onClick={onClose} sx={{ textTransform: "none" }}>{t("clipBridge.close")}</Button>
        {showForm ? (
          <Button variant="contained" disabled={busy || !clipA || !clipB || !chosen} onClick={make} sx={{ textTransform: "none" }}>
            {t("clipBridge.make")}
          </Button>
        ) : null}
      </DialogActions>
      <MediaPickerDialog
        open={Boolean(pickerFor)}
        kind="video"
        max={1}
        title={pickerFor === "b" ? t("clipBridge.pickB") : t("clipBridge.pickA")}
        onPick={(docs) => docs?.[0] && pick(pickerFor, docs[0])}
        onClose={() => setPickerFor(null)}
      />
    </Dialog>
  );
};

export default BridgeClipsDialog;
