import React, { useRef, useState } from "react";
import { Alert, Box, Button, Checkbox, Chip, FormControlLabel, Stack, Typography } from "@mui/material";
import { useNavigate } from "react-router-dom";
import { useUiTranslation } from "../../i18n";
import { longTakeFileUrl } from "../../api/longTakeService";
import { uploadFile } from "../../api/documentService";
import { formatUiError } from "../../utils/uiError";
import { issues } from "./timeline";

function Handoff({ take, onToCut }) {
  const { t } = useUiTranslation();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  // What went wrong, in the words of whatever refused: the reason decides what the person does next.
  const [failed, setFailed] = useState(null);
  const [added, setAdded] = useState(null);
  const send = async () => {
    setBusy(true);
    try {
      const response = await fetch(longTakeFileUrl(take.final_url));
      if (!response.ok) throw new Error(response.statusText || `HTTP ${response.status}`);
      const filename = take.id + "-" + take.final_url.split("/").at(-1);
      const result = await uploadFile(new File([await response.blob()], filename, { type: "video/mp4" }), null, "long-take");
      const id = result?.document_id ?? result?.data?.id ?? result?.id;
      if (!id) throw new Error("Missing document id");
      onToCut?.({ id, filename });
      setAdded(filename);
      setFailed(null);
    } catch (e) {
      setFailed(formatUiError(e?.response?.data || e) || " ");
    } finally {
      setBusy(false);
    }
  };
  const draft = { title: take.title || take.brief, text: [take.brief, take.plan.motion, take.plan.look].filter(Boolean).join("\n"),
    duration: take.duration_s };
  return <Stack direction="row" gap={1} flexWrap="wrap">
    <Button disabled={busy} onClick={send}>{t("longTake.tools.editor")}</Button>
    <Button onClick={() => navigate("/film-crew", { state: { longTakeDraft: draft } })}>{t("longTake.tools.crew")}</Button>
    <Button onClick={() => navigate("/audio", { state: { longTakeDraft: draft } })}>{t("longTake.tools.audio")}</Button>
    {failed && <Alert severity="error">{[t("longTake.tools.importFailed"), failed.trim()].filter(Boolean).join(" ")}</Alert>}
    {added && <Alert severity="success" onClose={() => setAdded(null)}>{t("longTake.tools.editorDone", { name: added })}</Alert>}
  </Stack>;
}

export default function RenderReview({ take, locked, history, onToCut }) {
  const { t } = useUiTranslation();
  const main = useRef(null);
  const other = useRef(null);
  const [duration, setDuration] = useState(0);
  const [compare, setCompare] = useState(null);
  const [loop, setLoop] = useState(null);
  const [slow, setSlow] = useState(false);
  const [remove, setRemove] = useState(null);
  const sync = () => {
    const a = main.current;
    const b = other.current;
    if (!a || !b || !b.readyState) return;
    if (Math.abs(b.currentTime - a.currentTime) > 0.08) b.currentTime = Math.min(a.currentTime, b.duration);
    b.playbackRate = a.playbackRate;
    if (a.paused) b.pause();
    else if (b.paused && a.currentTime < b.duration) b.play().catch(() => {});
  };
  const play = (at) => {
    setLoop(at);
    if (at != null) {
      main.current.currentTime = Math.max(0, at - 1);
      main.current.play().catch(() => {});
    }
  };
  const isClips = take?.method === "clips";
  const marks = isClips ? [] : issues(take, duration);
  if (isClips) {
    return <Stack spacing={1.5}>
      {take.final_stale && <Alert severity="warning">{t("longTake.clips.playerStale")}</Alert>}
      {take.final_url && (
        <video ref={main} controls muted={!take.song} loop src={longTakeFileUrl(take.final_url)}
          style={{ width: "100%", maxHeight: "42vh", background: "black", borderRadius: 8 }} />
      )}
      <Typography variant="subtitle2">{t("longTake.clips.earlierJoined")}</Typography>
      {(take.versions || []).map((v, i) => <Stack key={v.id} direction="row" alignItems="center" gap={1} flexWrap="wrap"
        sx={{ p: 1, borderRadius: 1, bgcolor: "action.hover" }}>
        <Box sx={{ flex: 1 }}>
          <Typography variant="body2">#{v.number ?? take.versions.length - i} · {v.size ? t(`longTake.size.${v.size}`, { defaultValue: v.size }) : ""} · {v.duration_s} s · {new Date(v.created_at).toLocaleString()}</Typography>
        </Box>
        <Button component="a" href={longTakeFileUrl(v.url)} download sx={{ textTransform: "none" }}>{t("longTake.actions.download")}</Button>
        {(!v.current || take.final_stale) && <Button disabled={locked} onClick={() => history("restore", v.id)} sx={{ textTransform: "none" }}>
          {t("longTake.clips.restoreJoined")}
        </Button>}
        {!v.current && <Button disabled={locked} sx={{ textTransform: "none" }} onClick={() => {
          if (remove !== v.id) setRemove(v.id);
          else history("delete", v.id);
        }}>{t(remove === v.id ? "longTake.tools.confirm" : "longTake.tools.delete")}</Button>}
        {remove === v.id && <Button onClick={() => setRemove(null)} sx={{ textTransform: "none" }}>{t("common.cancel")}</Button>}
      </Stack>)}
    </Stack>;
  }
  return <Stack spacing={1.5}>
    {take.final_stale && <Alert severity="warning">{t("longTake.player.stale")}</Alert>}
    {take.final_url && <>
    <Stack direction="row" spacing={1}>
      <video ref={main} controls muted loop src={longTakeFileUrl(take.final_url)}
        style={{ width: compare ? "50%" : "100%", maxHeight: "45vh", background: "black" }}
        onLoadedMetadata={(e) => setDuration(e.currentTarget.duration)}
        onPlay={sync} onPause={sync} onSeeked={sync} onRateChange={sync}
        onTimeUpdate={(e) => {
          const v = e.currentTarget;
          if (loop != null && (v.currentTime > loop + 1 || v.currentTime < loop - 1.1)) v.currentTime = Math.max(0, loop - 1);
          sync();
        }} />
      {compare && <video ref={other} muted src={longTakeFileUrl(compare)} onLoadedData={sync}
        style={{ width: "49%", maxHeight: "45vh", background: "black" }} />}
    </Stack>
    <Stack direction="row" flexWrap="wrap" alignItems="center" gap={1}>
      <FormControlLabel label="0.5×" control={<Checkbox checked={slow} onChange={(_, value) => {
        setSlow(value); main.current.playbackRate = value ? 0.5 : 1;
      }} />} />
      {loop != null && <Button onClick={() => play(null)}>{t("longTake.tools.stopLoop")}</Button>}
      {take.raw_url && take.raw_url !== take.final_url &&
        <Button variant={compare === take.raw_url ? "contained" : "outlined"} onClick={() => setCompare(take.raw_url)}>{t("longTake.tools.raw")}</Button>}
      {compare && <Button onClick={() => setCompare(null)}>{t("longTake.tools.single")}</Button>}
    </Stack>
    <Typography variant="body2">{t(marks.length ? "longTake.tools.flags" : "longTake.tools.none")}</Typography>
    <Stack direction="row" gap={1} flexWrap="wrap">
      {marks.map(({ at, flags, planned }) => <Chip key={at} color={loop === at ? "primary" : "default"}
        onClick={() => play(at)} label={[at.toFixed(2) + " s", ...flags.map((flag) => t("longTake.tools." + flag)),
          planned && t("longTake.tools.planned")].filter(Boolean).join(" · ")} />)}
    </Stack>
    {!take.final_stale && <Handoff take={take} onToCut={onToCut} />}
    </>}
    {(take.versions || []).map((v, i) => <Stack key={v.id} direction="row" alignItems="center" gap={1} flexWrap="wrap"
      sx={{ p: 1, borderRadius: 1, bgcolor: "action.hover" }}>
      <Box sx={{ flex: 1 }}>
        <Typography variant="body2">V{v.number ?? take.versions.length - i} · {v.size} · {v.duration_s} s · {new Date(v.created_at).toLocaleString()}</Typography>
        <Typography variant="caption">{t("longTake.tools.seed", { seed: v.seed })} {v.seconds && " · " + v.seconds + " s"}</Typography>
      </Box>
      <Button component="a" href={longTakeFileUrl(v.url)} download>{t("longTake.actions.download")}</Button>
      {take.final_url && !v.current && <Button variant={compare === v.url ? "contained" : "text"} onClick={() => setCompare(v.url)}>{t("longTake.tools.compare")}</Button>}
      {(!v.current || take.final_stale) && <Button disabled={locked} onClick={() => history("restore", v.id)}>{t("longTake.tools.restore")}</Button>}
      {!v.current && <Button disabled={locked} onClick={() => {
        if (remove !== v.id) setRemove(v.id);
        else history("delete", v.id);
      }}>{t(remove === v.id ? "longTake.tools.confirm" : "longTake.tools.delete")}</Button>}
      {remove === v.id && <Button onClick={() => setRemove(null)}>{t("common.cancel")}</Button>}
    </Stack>)}
  </Stack>;
}
