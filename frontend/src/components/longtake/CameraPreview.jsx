import React, { useEffect, useRef, useState } from "react";
import { Alert, Box, Button, MenuItem, Slider, Stack, TextField, Typography } from "@mui/material";
import { useUiTranslation } from "../../i18n";
import { longTakeFileUrl } from "../../api/longTakeService";
import { clamp, comparePixels, forward, pose, schedule } from "./timeline";

const presetsKey = "longTake.cameraPresets.v1";

function inspect(url) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => {
      try {
        const canvas = document.createElement("canvas");
        canvas.width = 64;
        canvas.height = 36;
        const ctx = canvas.getContext("2d");
        ctx.drawImage(img, 0, 0, 64, 36);
        resolve(ctx.getImageData(0, 0, 64, 36).data);
      } catch (error) { reject(error); }
    };
    img.onerror = reject;
    img.src = longTakeFileUrl(url);
  });
}

export default function CameraPreview({ take, locked, save, nest, shift }) {
  const { t } = useUiTranslation();
  const { plan, layout, settings } = take;
  const keys = plan.keyframes;
  const [segments, setSegments] = useState(plan.segments);
  const [anchor, setAnchor] = useState(settings.nest_anchor || [0.5, 0.5]);
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [warnings, setWarnings] = useState([]);
  const [name, setName] = useState("");
  const [presets, setPresets] = useState(() => {
    try { return JSON.parse(localStorage.getItem(presetsKey)) || []; } catch { return []; }
  });
  const startAt = useRef(0);
  const maximum = layout.frames_per_segment - 1;
  const legs = schedule(segments, layout);
  const duration = legs.at(-1).end;
  const leg = legs.find((s) => time < s.end) || legs.at(-1);
  const pair = keys.slice(leg.index, leg.index + 2);
  const ready = keys.every((k) => k.url && k.status === "done");
  const zoom = nest.moves.includes(plan.move) || segments.some((s) => s.direction === "pull_back");
  const timed = (settings.engine || "single_pass") === "single_pass" && settings.prompt_schedule !== "stretches";
  const styles = pose(leg, time, plan.move, { ...settings, nest_anchor: anchor }, shift, nest.default_zoom);
  const targetChanged = anchor.some((value, i) => value !== (settings.nest_anchor?.[i] ?? 0.5));

  useEffect(() => {
    if (!playing) return undefined;
    let id;
    const start = performance.now();
    const tick = (now) => {
      const next = startAt.current + (now - start) / 1000;
      setTime(Math.min(next, duration));
      if (next >= duration) setPlaying(false);
      else id = requestAnimationFrame(tick);
    };
    id = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(id);
  }, [playing, duration]);

  useEffect(() => {
    if (!ready) return undefined;
    let active = true;
    Promise.all(keys.map((k) => inspect(k.url))).then((pixels) => {
      if (active) setWarnings(pixels.slice(1).map((p, i) => comparePixels(pixels[i], p)));
    }).catch(() => { if (active) setWarnings(["unavailable"]); });
    return () => { active = false; };
  }, [ready, keys]);

  const edit = (i, patch) => {
    setPlaying(false);
    setTime(legs[i].start);
    setSegments(segments.map((s, j) => j === i ? { ...s, ...patch } : s));
  };
  const rows = segments.map(({ index, frames, direction, ease }) =>
    ({ index, frames: frames ?? maximum, direction: direction || plan.move, ease: ease || "linear" }));
  const changes = rows.filter((r, i) => r.frames !== (plan.segments[i].frames ?? maximum) ||
    r.direction !== (plan.segments[i].direction || plan.move) || r.ease !== (plan.segments[i].ease || "linear"));
  const store = (list) => {
    try {
      localStorage.setItem(presetsKey, JSON.stringify(list));
      setPresets(list);
    } catch { setWarnings(["storage"]); }
  };
  const pick = (event) => {
    if (!zoom || locked) return;
    const rect = event.currentTarget.getBoundingClientRect();
    setAnchor([clamp((event.clientX - rect.left) / rect.width), clamp((event.clientY - rect.top) / rect.height)]);
  };
  return <Stack spacing={1.5}>
    <Typography variant="body2">{t("longTake.tools.approximate")}</Typography>
    <Box sx={{ display: "grid", gridTemplateColumns: { xs: "1fr", md: "3fr 2fr" }, gap: 2 }}>
      <Box>
        <Box sx={{ position: "relative", overflow: "hidden", bgcolor: "black", aspectRatio: settings.width + "/" + settings.height,
          mx: "auto", maxHeight: "44vh", cursor: zoom ? "crosshair" : "default", touchAction: zoom ? "none" : "auto" }}
          onPointerDown={(e) => { if (zoom) e.currentTarget.setPointerCapture(e.pointerId); pick(e); }}
          onPointerMove={(e) => { if (e.buttons === 1) pick(e); }}>
          {pair.map((k, i) => k.url && <img key={k.index} alt={k.frame} draggable={false} src={longTakeFileUrl(k.url)}
            style={{ position: "absolute", width: "100%", height: "100%", inset: 0, ...styles[i] }} />)}
          {zoom && !playing && <Box sx={{ position: "absolute", left: anchor[0] * 100 + "%", top: anchor[1] * 100 + "%",
            zIndex: 2, width: 20, height: 20, borderRadius: "50%", border: "2px solid white", boxShadow: "0 0 0 1px black", transform: "translate(-50%,-50%)" }} />}
        </Box>
        <Stack direction="row" spacing={2} alignItems="center">
          <Button disabled={!ready} onClick={() => { startAt.current = time >= duration ? 0 : time; setPlaying(!playing); }}>
            {t(playing ? "longTake.tools.pause" : "longTake.tools.play")}
          </Button>
          <Slider aria-label={t("longTake.tools.seek")} value={Math.min(time, duration)} min={0} max={duration} step={0.01}
            marks={legs.map(({ start }) => ({ value: start }))} onChange={(_, v) => { setPlaying(false); setTime(v); }} />
          <Typography noWrap variant="caption">{time.toFixed(2)} / {duration} s</Typography>
        </Stack>
        {zoom && <>
          <Typography variant="caption">{t("longTake.tools.anchor")}</Typography>
          <Stack direction="row" spacing={3} sx={{ px: 1 }}>
            {anchor.map((v, i) => <Slider key={i} aria-label={i ? "Y" : "X"} value={v} step={0.01} min={0} max={1}
              disabled={locked} onChange={(_, n) => setAnchor(anchor.map((x, j) => i === j ? n : x))} />)}
          </Stack>
        </>}
        {!ready && <Alert severity="info">{t("longTake.tools.incomplete")}</Alert>}
        {warnings.map((key, i) => key && <Alert key={i} severity="warning">{t("longTake.tools." + key, { number: i + 2 })}</Alert>)}
      </Box>
      {timed && <Stack spacing={1.5} sx={{ maxHeight: "54vh", overflow: "auto", p: 1 }}>
        {legs.map((s, i) => {
          const nested = keys[plan.move === "push_in" ? i : i + 1].source === "nest" && !s.turn;
          return <Box key={i} sx={{ p: 1.5, borderRadius: 1, bgcolor: leg.index === i ? "action.selected" : "action.hover" }}>
            <Button size="small" onClick={() => { setPlaying(false); setTime(s.start); }}>{s.start} – {s.end} s</Button>
            <Slider aria-label={t("longTake.tools.length", { number: i + 1 })} min={Math.ceil(maximum / 8) * 4}
              max={maximum} step={4} value={s.frames ?? maximum} disabled={locked}
              onChange={(_, frames) => edit(i, { frames })} />
            <Stack direction="row" spacing={1}>
              {nested && forward.includes(plan.move) && <TextField select fullWidth size="small" label={t("longTake.move.label")}
                disabled={locked} value={s.direction || plan.move} onChange={(e) => edit(i, { direction: e.target.value })}>
                {forward.map((m) => <MenuItem key={m} value={m}>{t("longTake.move." + m)}</MenuItem>)}
              </TextField>}
              {nested && (zoom || forward.includes(plan.move)) && <TextField select fullWidth size="small" label={t("longTake.tools.easing")}
                disabled={locked} value={s.ease || "linear"} onChange={(e) => edit(i, { ease: e.target.value })}>
                {["linear", "in", "out"].map((m) => <MenuItem key={m} value={m}>{t("longTake.tools." + m)}</MenuItem>)}
              </TextField>}
            </Stack>
          </Box>;
        })}
      </Stack>}
    </Box>
    {timed && <Stack direction="row" gap={1} flexWrap="wrap">
      <TextField size="small" label={t("longTake.tools.preset")} value={name} onChange={(e) => setName(e.target.value)} />
      <Button disabled={!name.trim()} onClick={() => {
        store([...presets.filter((p) => p.name !== name.trim()), { name: name.trim(), move: plan.move, rows, anchor, maximum }]);
        setName("");
      }}>{t("longTake.tools.keep")}</Button>
      {presets.filter((p) => p.rows.length === rows.length && p.move === plan.move && p.maximum === maximum).map((p) =>
        <Button variant="outlined" key={p.name} onClick={() => {
          setPlaying(false); setTime(0); setAnchor(p.anchor);
          setSegments(segments.map((s, i) => ({ ...s, ...p.rows[i] })));
        }}>{p.name}</Button>)}
    </Stack>}
    <Button disabled={locked || duration < 4 || (!changes.length && !targetChanged)} variant="contained" onClick={() => save({
      ...(zoom && targetChanged ? { settings: { nest_anchor: anchor } } : {}),
      segments: timed ? changes : [],
    })}>{t("longTake.tools.apply")}</Button>
  </Stack>;
}
