// Turn a stretch of a video in the library into an animated GIF. The backend
// runs ffmpeg with a palette built from the clip and registers the GIF as a
// new file under Videos/GIF; the source video is left alone.
//
// Picking a video asks the backend for its facts and the settings suited to
// it (/video-gif/probe); those fill the form once, and whatever the person
// changes afterwards stands. Size and shape choices come from the source.
//
// Opened from the nav, or from "Make GIF" on a video's file menu, which
// passes ?document=<id> so the video is already picked.
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import axios from "axios";
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  FormControl,
  FormControlLabel,
  InputLabel,
  MenuItem,
  Select,
  Slider,
  Stack,
  Switch,
  TextField,
  Typography,
} from "@mui/material";
import { GifBox as GifBoxIcon } from "@mui/icons-material";
import PageLayout from "../components/layout/PageLayout";
import { CardWorkspace } from "../components/board";
import { listVideoDocuments } from "../api/videoOverlayService";
import { convertVideoToGif, getGifLimits, probeVideoForGif } from "../api/videoGifService";
import { formatUiError } from "../utils/uiError";
import { useUiTranslation } from "../i18n";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";

// Used until /video-gif/limits answers; the backend checks again either way.
const FALLBACK_LIMITS = {
  default_duration_s: 10,
  max_duration_s: 30,
  default_fps: 12,
  min_fps: 4,
  max_fps: 30,
  default_width: 480,
  min_width: 120,
  max_width: 960,
  bytes_per_pixel_frame: 0.6,
};

const ASPECT_IDS = ["original", "1:1", "4:5", "9:16", "16:9"];

const downloadUrl = (id) => `${API_BASE}/files/document/${id}/download`;

const even = (n) => Math.max(2, Math.round(n / 2) * 2);

// Same rounding as output_height in backend/services/video_to_gif.py.
const heightFor = (cropW, cropH, width) => even((cropH * width) / cropW);

const round1 = (n) => Math.round(n * 10) / 10;

const VideoToGifPage = () => {
  const { t } = useUiTranslation();
  const [searchParams] = useSearchParams();
  const requestedId = Number(searchParams.get("document")) || "";

  const [limits, setLimits] = useState(FALLBACK_LIMITS);
  const [videos, setVideos] = useState([]);
  const [loadingVideos, setLoadingVideos] = useState(false);
  const [selectedDocId, setSelectedDocId] = useState(requestedId);

  // From /video-gif/probe for the picked video.
  const [probe, setProbe] = useState(null);
  const [probing, setProbing] = useState(false);
  const [playerDuration, setPlayerDuration] = useState(null);

  const [start, setStart] = useState("0");
  const [duration, setDuration] = useState(String(FALLBACK_LIMITS.default_duration_s));
  const [fps, setFps] = useState(FALLBACK_LIMITS.default_fps);
  const [width, setWidth] = useState(FALLBACK_LIMITS.default_width);
  const [aspect, setAspect] = useState("original");
  const [loop, setLoop] = useState(true);

  const [converting, setConverting] = useState(false);
  const [error, setError] = useState(null);
  const [result, setResult] = useState(null);
  const videoRef = useRef(null);

  useEffect(() => {
    getGifLimits()
      .then((data) => {
        if (!data) return;
        setLimits((prev) => ({ ...prev, ...data }));
        setFps(data.default_fps);
        setWidth(data.default_width);
        setDuration(String(data.default_duration_s));
      })
      .catch(() => {});
  }, []);

  const refreshVideos = useCallback(async () => {
    setLoadingVideos(true);
    try {
      let list = await listVideoDocuments();
      // A video opened from its file menu may be older than the newest 200.
      if (requestedId && !list.some((v) => v.id === requestedId)) {
        try {
          const res = await axios.get(`${API_BASE}/files/document/${requestedId}`);
          const doc = res.data?.data;
          if (doc) list = [doc, ...list];
        } catch {
          // The file is gone; the picker just will not preselect it.
        }
      }
      setVideos(list);
    } catch (e) {
      console.error("Could not list videos:", e);
      setError(t("videoGif.loadFailed"));
    } finally {
      setLoadingVideos(false);
    }
  }, [requestedId, t]);

  useEffect(() => { refreshVideos(); }, [refreshVideos]);

  const selectedVideo = useMemo(
    () => videos.find((v) => v.id === selectedDocId),
    [videos, selectedDocId],
  );

  // Read the picked video and apply the settings suggested for it, once.
  useEffect(() => {
    if (!selectedVideo) return undefined;
    let cancelled = false;
    setProbing(true);
    setProbe(null);
    probeVideoForGif(selectedVideo.id)
      .then((data) => {
        if (cancelled || !data) return;
        setProbe(data);
        const s = data.suggestion || {};
        setStart(String(s.start ?? 0));
        setDuration(String(s.duration ?? limits.default_duration_s));
        setFps(s.fps ?? limits.default_fps);
        setWidth(s.width ?? limits.default_width);
        setAspect(s.aspect || "original");
      })
      .catch((e) => {
        // The form keeps the general defaults; the backend still checks them.
        console.error("Could not read the video:", e);
      })
      .finally(() => { if (!cancelled) setProbing(false); });
    return () => { cancelled = true; };
    // Only a new video re-applies the suggestion; later edits are the person's.
  }, [selectedVideo?.id]);

  const source = probe?.source;
  const sourceDuration = source?.duration ?? playerDuration;
  const aspects = useMemo(() => {
    const byId = Object.fromEntries((probe?.aspects || []).map((a) => [a.id, a]));
    return ASPECT_IDS.filter((id) => byId[id]).map((id) => byId[id]);
  }, [probe]);
  const crop = aspects.find((a) => a.id === aspect) || aspects[0];

  // Never wider than the cropped frame or the limit.
  const widthCap = crop ? Math.min(crop.crop_width, limits.max_width) : limits.max_width;
  const outWidth = Math.min(width, widthCap);
  const outHeight = crop ? heightFor(crop.crop_width, crop.crop_height, outWidth) : null;

  // A shape change keeps the output about the same number of pixels, so the
  // estimated size stays put instead of jumping with the crop.
  const widthForAspect = useCallback((target) => {
    if (!crop || !target) return width;
    const area = outWidth * heightFor(crop.crop_width, crop.crop_height, outWidth);
    const w = even(Math.sqrt((area * target.crop_width) / target.crop_height));
    const lower = Math.min(limits.min_width, target.crop_width);
    return Math.max(lower, Math.min(w, target.crop_width, limits.max_width));
  }, [crop, outWidth, width, limits.min_width, limits.max_width]);

  const changeAspect = (id) => {
    const target = aspects.find((a) => a.id === id);
    setWidth(widthForAspect(target));
    setAspect(id);
  };

  const sizeOptions = useMemo(() => {
    if (!crop) return [];
    const options = crop.sizes.map((s) => ({ ...s }));
    if (!options.some((s) => s.width === outWidth)) {
      const suggested = probe?.suggestion?.width === outWidth && probe?.suggestion?.aspect === aspect;
      options.push({
        label: suggested ? "suggested" : "custom",
        width: outWidth,
        height: heightFor(crop.crop_width, crop.crop_height, outWidth),
      });
      options.sort((a, b) => b.width - a.width);
    }
    return options;
  }, [crop, outWidth, probe, aspect]);

  const sizeLabel = (s) => {
    if (s.label === "native") return t("videoGif.sizeNative", { width: s.width, height: s.height });
    if (s.label === "suggested") return t("videoGif.sizeSuggested", { width: s.width, height: s.height });
    if (s.label === "custom") return t("videoGif.sizeCustom", { width: s.width, height: s.height });
    return t("videoGif.sizeFraction", { width: s.width, height: s.height, fraction: s.label });
  };

  const startNum = Math.max(0, Number(start) || 0);
  const lengthNum = Math.max(0, Number(duration) || 0);
  const endNum = sourceDuration ? Math.min(sourceDuration, startNum + lengthNum) : startNum + lengthNum;
  const effectiveLength = Math.max(0, endNum - startNum);

  // Frames above the source rate only repeat frames.
  const fpsCap = source?.fps
    ? Math.max(limits.min_fps, Math.min(limits.max_fps, Math.ceil(source.fps)))
    : limits.max_fps;

  const ratio = probe?.suggestion?.bytes_per_pixel_frame || limits.bytes_per_pixel_frame;
  const estimateMb = outHeight
    ? (ratio * outWidth * outHeight * Math.max(1, Math.round(effectiveLength * fps))) / 1e6
    : null;
  const overLimit = lengthNum > limits.max_duration_s;

  const seek = (seconds) => {
    const el = videoRef.current;
    if (el && Number.isFinite(seconds)) el.currentTime = seconds;
  };

  const changeRange = (_e, value, activeThumb) => {
    if (!Array.isArray(value)) return;
    let [a, b] = value;
    const span = limits.max_duration_s;
    if (b - a > span) {
      if (activeThumb === 0) b = a + span;
      else a = b - span;
    }
    setStart(String(round1(a)));
    setDuration(String(round1(Math.max(0.1, b - a))));
    seek(activeThumb === 0 ? a : b);
  };

  const wholeClip = () => {
    if (!sourceDuration) return;
    setStart("0");
    setDuration(String(round1(Math.min(sourceDuration, limits.max_duration_s))));
    seek(0);
  };

  const pickVideo = (id) => {
    setSelectedDocId(id);
    setPlayerDuration(null);
    setResult(null);
  };

  const startAtPlayhead = () => {
    const at = videoRef.current?.currentTime;
    if (typeof at === "number") setStart(at.toFixed(1));
  };

  const handleConvert = async () => {
    if (!selectedDocId) {
      setError(t("videoGif.pickFirst"));
      return;
    }
    setConverting(true);
    setError(null);
    setResult(null);
    try {
      const doc = await convertVideoToGif({
        documentId: selectedDocId,
        start: startNum,
        duration: duration === "" ? undefined : Number(duration),
        fps,
        width: outWidth,
        aspect,
        loop,
      });
      setResult({ ...doc, full_url: `${downloadUrl(doc.id)}?v=${doc.updated_at || doc.id}` });
    } catch (e) {
      console.error("GIF conversion failed:", e);
      setError(
        e.response?.data?.error?.message ||
        e.response?.data?.message ||
        e.message ||
        t("videoGif.failed"),
      );
    } finally {
      setConverting(false);
    }
  };

  const gif = result?.gif;
  const busy = converting || probing;

  return (
    <PageLayout title={t("videoGif.title")} subtitle={t("videoGif.subtitle")}>
      <CardWorkspace
        boardKey="video-gif"
        cards={[
          {
            id: "settings",
            title: t("layout.board.cards.settings"),
            layout: { x: 0, y: 0, w: 75, h: 80 },
            body: (
              <Box sx={{ p: 1.5 }}>
                <Stack spacing={2}>
                  <Box sx={{ display: "flex", alignItems: "center", gap: 1 }}>
                    <GifBoxIcon color="primary" />
                    <Typography variant="h6" sx={{ fontWeight: "bold" }}>{t("videoGif.sourceVideo")}</Typography>
                  </Box>

                  <FormControl variant="filled" fullWidth size="small">
                    <InputLabel>{t("videoGif.pickVideo")}</InputLabel>
                    <Select
                      value={selectedVideo ? selectedDocId : ""}
                      onChange={(e) => pickVideo(e.target.value)}
                      disabled={loadingVideos || converting}
                      sx={{ borderRadius: 2 }}
                      MenuProps={{ slotProps: { paper: { sx: { maxHeight: 360 } } } }}
                    >
                      {videos.length === 0 && (
                        <MenuItem value="" disabled>
                          {loadingVideos ? t("videoGif.loading") : t("videoGif.noVideos")}
                        </MenuItem>
                      )}
                      {videos.map((v) => (
                        <MenuItem key={v.id} value={v.id}>{v.filename}</MenuItem>
                      ))}
                    </Select>
                  </FormControl>
                  {selectedVideo && (
                    <Typography variant="caption" sx={{ opacity: 0.7, mt: -1 }}>
                      {probing && t("videoGif.probing")}
                      {!probing && source && t("videoGif.sourceFacts", {
                        width: source.width,
                        height: source.height,
                        aspect: source.aspect,
                        fps: round1(source.fps),
                        seconds: round1(source.duration),
                      })}
                    </Typography>
                  )}

                  {selectedVideo && sourceDuration > 0 && (
                    <Box>
                      <Box sx={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
                        <Typography variant="caption" sx={{ fontWeight: "bold" }}>
                          {t("videoGif.range", {
                            start: round1(startNum),
                            end: round1(endNum),
                            length: round1(effectiveLength),
                          })}
                        </Typography>
                        <Button size="small" variant="text" onClick={wholeClip} disabled={busy}>
                          {t("videoGif.wholeClip")}
                        </Button>
                      </Box>
                      <Slider
                        value={[Math.min(startNum, sourceDuration), endNum]}
                        min={0}
                        max={round1(sourceDuration)}
                        step={0.1}
                        disableSwap
                        onChange={changeRange}
                        disabled={busy}
                        valueLabelDisplay="auto"
                        getAriaLabel={(i) => (i === 0 ? t("videoGif.start") : t("videoGif.end"))}
                      />
                    </Box>
                  )}

                  <Box sx={{ display: "flex", gap: 1.5, alignItems: "flex-start" }}>
                    <TextField
                      label={t("videoGif.start")}
                      type="number"
                      variant="filled"
                      size="small"
                      value={start}
                      onChange={(e) => setStart(e.target.value)}
                      slotProps={{ htmlInput: { min: 0, step: 0.1 } }}
                      sx={{ flex: 1 }}
                    />
                    <TextField
                      label={t("videoGif.duration")}
                      type="number"
                      variant="filled"
                      size="small"
                      value={duration}
                      onChange={(e) => setDuration(e.target.value)}
                      error={overLimit}
                      helperText={t("videoGif.durationHelp", { max: limits.max_duration_s })}
                      slotProps={{ htmlInput: { min: 0.1, max: limits.max_duration_s, step: 0.5 } }}
                      sx={{ flex: 1 }}
                    />
                  </Box>
                  {selectedVideo && (
                    <Box sx={{ mt: -1.5 }}>
                      <Button size="small" variant="text" onClick={startAtPlayhead} disabled={busy}>
                        {t("videoGif.startAtPlayhead")}
                      </Button>
                    </Box>
                  )}

                  <Box>
                    <Typography variant="caption" sx={{ fontWeight: "bold" }}>{t("videoGif.fps", { fps })}</Typography>
                    <Slider
                      value={Math.min(fps, fpsCap)}
                      min={limits.min_fps}
                      max={fpsCap}
                      step={1}
                      onChange={(_e, v) => setFps(v)}
                      disabled={busy}
                    />
                  </Box>

                  {crop && (
                    <Box sx={{ display: "flex", gap: 1.5 }}>
                      <FormControl variant="filled" size="small" sx={{ flex: 1 }}>
                        <InputLabel>{t("videoGif.aspect")}</InputLabel>
                        <Select
                          value={aspect}
                          onChange={(e) => changeAspect(e.target.value)}
                          disabled={busy}
                          sx={{ borderRadius: 2 }}
                        >
                          {aspects.map((a) => {
                            const w = a.id === aspect ? outWidth : widthForAspect(a);
                            const h = heightFor(a.crop_width, a.crop_height, w);
                            return (
                              <MenuItem key={a.id} value={a.id}>
                                {a.id === "original"
                                  ? t("videoGif.aspectOriginal", { width: w, height: h })
                                  : t("videoGif.aspectCrop", { aspect: a.id, width: w, height: h })}
                              </MenuItem>
                            );
                          })}
                        </Select>
                      </FormControl>
                      <FormControl variant="filled" size="small" sx={{ flex: 1 }}>
                        <InputLabel>{t("videoGif.size")}</InputLabel>
                        <Select
                          value={outWidth}
                          onChange={(e) => setWidth(e.target.value)}
                          disabled={busy}
                          sx={{ borderRadius: 2 }}
                        >
                          {sizeOptions.map((s) => (
                            <MenuItem key={`${s.label}-${s.width}`} value={s.width}>{sizeLabel(s)}</MenuItem>
                          ))}
                        </Select>
                      </FormControl>
                    </Box>
                  )}

                  <Box sx={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
                    <FormControlLabel
                      control={<Switch checked={loop} onChange={(e) => setLoop(e.target.checked)} size="small" />}
                      label={<Typography variant="caption">{t("videoGif.loop")}</Typography>}
                    />
                    {estimateMb != null && (
                      <Typography
                        variant="body2"
                        sx={{ fontWeight: "bold" }}
                        title={t("videoGif.estimateHelp")}
                      >
                        {t("videoGif.estimate", { size: estimateMb.toFixed(1) })}
                      </Typography>
                    )}
                  </Box>

                  {error && <Alert severity="error" onClose={() => setError(null)}>{formatUiError(error)}</Alert>}

                  <Button
                    variant="contained"
                    size="large"
                    startIcon={converting ? <CircularProgress size={20} color="inherit" /> : <GifBoxIcon />}
                    disabled={busy || !selectedVideo}
                    onClick={handleConvert}
                    sx={{ py: 1.5, borderRadius: 2 }}
                  >
                    {converting ? t("videoGif.converting") : t("videoGif.convert")}
                  </Button>
                </Stack>
              </Box>
            ),
          },
          {
            id: "preview",
            title: t("videoGif.preview"),
            layout: { x: 75, y: 0, w: 100, h: 80 },
            body: (
              <Box sx={{ p: 1.5 }}>
                {result ? (
                  <Stack spacing={1.5}>
                    <Typography variant="body2" sx={{ opacity: 0.7 }}>{result.filename}</Typography>
                    <Box sx={{ borderRadius: 2, overflow: "hidden", bgcolor: "#000", textAlign: "center" }}>
                      <img
                        key={result.id}
                        src={result.full_url}
                        alt={result.filename}
                        style={{ maxWidth: "100%", display: "inline-block" }}
                      />
                    </Box>
                    {gif && (
                      <Typography variant="caption" sx={{ opacity: 0.7 }}>
                        {t("videoGif.resultInfo", {
                          size: (gif.size_bytes / 1024 / 1024).toFixed(1),
                          width: gif.width,
                          height: gif.height,
                          frames: gif.frames,
                        })}
                      </Typography>
                    )}
                    <Box sx={{ display: "flex", gap: 1 }}>
                      <Button
                        variant="outlined"
                        size="small"
                        component="a"
                        href={result.full_url}
                        download={result.filename}
                      >
                        {t("videoGif.download")}
                      </Button>
                      <Button variant="text" size="small" onClick={() => setResult(null)}>
                        {t("videoGif.backToVideo")}
                      </Button>
                    </Box>
                    <Typography variant="caption" sx={{ opacity: 0.6 }}>{t("videoGif.savedTo")}</Typography>
                  </Stack>
                ) : selectedVideo ? (
                  <Stack spacing={1.5}>
                    <Typography variant="body2" sx={{ opacity: 0.7 }}>{selectedVideo.filename}</Typography>
                    <Box sx={{ borderRadius: 2, overflow: "hidden", bgcolor: "#000" }}>
                      <video
                        ref={videoRef}
                        key={selectedVideo.id}
                        src={downloadUrl(selectedVideo.id)}
                        controls
                        muted
                        onLoadedMetadata={(e) => setPlayerDuration(e.currentTarget.duration)}
                        style={{ width: "100%", display: "block" }}
                      />
                    </Box>
                  </Stack>
                ) : (
                  <Typography variant="body2" sx={{ opacity: 0.5 }}>{t("videoGif.previewHint")}</Typography>
                )}
              </Box>
            ),
          },
        ]}
      />
    </PageLayout>
  );
};

export default VideoToGifPage;
