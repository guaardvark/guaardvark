// Turn a stretch of a video in the library into an animated GIF. The backend
// runs ffmpeg with a palette built from the clip and registers the GIF as a
// new file under Videos/GIF; the source video is left alone.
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
import { convertVideoToGif, getGifLimits } from "../api/videoGifService";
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
};

const WIDTH_CHOICES = [240, 320, 480, 640, 800, 960];

const downloadUrl = (id) => `${API_BASE}/files/document/${id}/download`;

const VideoToGifPage = () => {
  const { t } = useUiTranslation();
  const [searchParams] = useSearchParams();
  const requestedId = Number(searchParams.get("document")) || "";

  const [limits, setLimits] = useState(FALLBACK_LIMITS);
  const [videos, setVideos] = useState([]);
  const [loadingVideos, setLoadingVideos] = useState(false);
  const [selectedDocId, setSelectedDocId] = useState(requestedId);
  const [sourceDuration, setSourceDuration] = useState(null);

  const [start, setStart] = useState("0");
  const [duration, setDuration] = useState(String(FALLBACK_LIMITS.default_duration_s));
  const [fps, setFps] = useState(FALLBACK_LIMITS.default_fps);
  const [width, setWidth] = useState(FALLBACK_LIMITS.default_width);
  const [loop, setLoop] = useState(true);

  const [converting, setConverting] = useState(false);
  const [error, setError] = useState(null);
  const [result, setResult] = useState(null);
  const videoRef = useRef(null);

  useEffect(() => {
    getGifLimits()
      .then((data) => {
        if (!data) return;
        setLimits(data);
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

  const pickVideo = (id) => {
    setSelectedDocId(id);
    setSourceDuration(null);
    setStart("0");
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
        start: Number(start) || 0,
        duration: duration === "" ? undefined : Number(duration),
        fps,
        width,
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

  const widthChoices = WIDTH_CHOICES.filter((w) => w >= limits.min_width && w <= limits.max_width);
  const gif = result?.gif;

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
                <Stack spacing={2.5}>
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
                      helperText={t("videoGif.durationHelp", { max: limits.max_duration_s })}
                      slotProps={{ htmlInput: { min: 0.1, max: limits.max_duration_s, step: 0.5 } }}
                      sx={{ flex: 1 }}
                    />
                  </Box>
                  {selectedVideo && (
                    <Box sx={{ display: "flex", alignItems: "center", gap: 1, mt: -1.5 }}>
                      <Button size="small" variant="text" onClick={startAtPlayhead} disabled={converting}>
                        {t("videoGif.startAtPlayhead")}
                      </Button>
                      {sourceDuration != null && (
                        <Typography variant="caption" sx={{ opacity: 0.6 }}>
                          {t("videoGif.videoLength", { seconds: sourceDuration.toFixed(1) })}
                        </Typography>
                      )}
                    </Box>
                  )}

                  <Box>
                    <Typography variant="caption" sx={{ fontWeight: "bold" }}>{t("videoGif.fps", { fps })}</Typography>
                    <Slider
                      value={fps}
                      min={limits.min_fps}
                      max={limits.max_fps}
                      step={1}
                      onChange={(_e, v) => setFps(v)}
                      disabled={converting}
                    />
                  </Box>

                  <FormControl variant="filled" fullWidth size="small">
                    <InputLabel>{t("videoGif.width")}</InputLabel>
                    <Select
                      value={width}
                      onChange={(e) => setWidth(e.target.value)}
                      disabled={converting}
                      sx={{ borderRadius: 2 }}
                    >
                      {widthChoices.map((w) => (
                        <MenuItem key={w} value={w}>{t("videoGif.widthPx", { width: w })}</MenuItem>
                      ))}
                    </Select>
                  </FormControl>

                  <FormControlLabel
                    control={<Switch checked={loop} onChange={(e) => setLoop(e.target.checked)} size="small" />}
                    label={<Typography variant="caption">{t("videoGif.loop")}</Typography>}
                  />

                  {error && <Alert severity="error" onClose={() => setError(null)}>{formatUiError(error)}</Alert>}

                  <Button
                    variant="contained"
                    size="large"
                    startIcon={converting ? <CircularProgress size={20} color="inherit" /> : <GifBoxIcon />}
                    disabled={converting || !selectedVideo}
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
                        onLoadedMetadata={(e) => setSourceDuration(e.currentTarget.duration)}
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
