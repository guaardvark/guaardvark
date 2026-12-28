// frontend/src/pages/ImageTo3DPage.jsx
// Studio > 3D: one picture in, a textured 3D model (.glb) out, on this GPU.
// A run is a tool job (generate_3d_model) polled until it finishes, so leaving
// the tab does not stop it; the job id is kept so a reload picks it up again.
// ?cast=<subject_id>:<sample_id> opens with an approved Cast sample chosen.

import React, { useCallback, useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import {
  Alert,
  Box,
  Button,
  Card,
  CardActionArea,
  CardMedia,
  Chip,
  CircularProgress,
  FormControlLabel,
  IconButton,
  LinearProgress,
  Link,
  MenuItem,
  Stack,
  Switch,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Tooltip,
  Typography,
} from "@mui/material";
import CloseIcon from "@mui/icons-material/Close";
import DownloadIcon from "@mui/icons-material/Download";
import CasinoIcon from "@mui/icons-material/Casino";
import DirectionsRunIcon from "@mui/icons-material/DirectionsRun";
import ViewInArIcon from "@mui/icons-material/ViewInAr";
import {
  deleteModel,
  getCapabilities,
  getJob,
  listModels,
  startMoves,
  startRun,
  uploadPhoto,
} from "../api/imageTo3dService";
import { loadRecentMedia, thumbnailUrl } from "../components/dashboard/recentMedia";
import { useInstallThen } from "../stores/useModelDownloadsStore";
import lazyWithReload from "../utils/lazyWithReload";
import { useUiTranslation } from "../i18n";
import { fullDateTime } from "../utils/relativeAge";
import { CardWorkspace } from "../components/board";
import { PagePrimaryAction } from "../components/layout/PageStatus";
import { usePageHasHeader } from "../components/layout/pageHeaderSlot";

const GlbViewer = lazyWithReload(() => import("../components/viewer/GlbViewer"));
const ImageModelsModal = lazyWithReload(() => import("../components/modals/ImageModelsModal"));

const POLL_WAIT_S = 20;
const PENDING_KEY = "imageTo3d.pendingJob.v1";
const MAX_SEED = 2 ** 31 - 1;
const MOVES_PACK = "figure-skeleton";
// What a figure does the moment its moves are ready.
const FIRST_MOVE = "Walk";

const readStored = (key) => {
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
};

const writeStored = (key, value) => {
  try {
    if (value === null) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Storage blocked: the page still works, it only forgets on reload.
  }
};

const castFromQuery = (search) => {
  const raw = new URLSearchParams(search).get("cast") || "";
  const [subjectId, sampleId] = raw.split(":").map((v) => Number.parseInt(v, 10));
  return Number.isFinite(subjectId) && Number.isFinite(sampleId) ? { subject_id: subjectId, sample_id: sampleId } : null;
};

const castImageUrl = (cast) => `/api/cast-library/subjects/${cast.subject_id}/samples/${cast.sample_id}/image`;

const ImageTo3DPage = () => {
  const { t } = useUiTranslation();
  const location = useLocation();
  const [caps, setCaps] = useState(null);
  const [capsError, setCapsError] = useState(null);
  const [installOpen, setInstallOpen] = useState(false);
  // { kind: "upload", url, name } | { kind: "library", documentId, url, name } | { kind: "cast", cast, url }
  const [source, setSource] = useState(() => {
    const cast = castFromQuery(location.search);
    return cast ? { kind: "cast", cast, url: castImageUrl(cast) } : null;
  });
  const [library, setLibrary] = useState(null);
  const [seed, setSeed] = useState("");
  // What the run under way makes: "model", "moves" or null.
  const [running, setRunning] = useState(null);
  const [job, setJob] = useState(null);
  const [error, setError] = useState(null);
  const [movesError, setMovesError] = useState(null);
  const [move, setMove] = useState("");
  const [models, setModels] = useState([]);
  const [current, setCurrent] = useState(null);
  const [clay, setClay] = useState(false);
  const [turntable, setTurntable] = useState(false);
  const [viewYaw, setViewYaw] = useState(0);
  // Bumped by a view button, so pressing Front again after the turntable faces the front.
  const [viewKey, setViewKey] = useState(0);
  const [uploading, setUploading] = useState(false);
  const pollingRef = useRef(null);
  // The newest answer, for an install that ends between two renders.
  const capsRef = useRef(null);
  const fileRef = useRef(null);

  const loadCaps = useCallback(async () => {
    try {
      const res = await getCapabilities();
      capsRef.current = res.data;
      setCaps(res.data);
      setCapsError(null);
    } catch (err) {
      setCapsError(err.message);
    }
  }, []);

  const loadModels = useCallback(async () => {
    try {
      const res = await listModels();
      const rows = res.data?.models || [];
      setModels(rows);
      return rows;
    } catch {
      return [];
    }
  }, []);

  useEffect(() => {
    loadCaps();
    loadModels().then((rows) => setCurrent((c) => c || rows[0] || null));
  }, [loadCaps, loadModels]);

  useEffect(() => {
    const cast = castFromQuery(location.search);
    if (cast) setSource({ kind: "cast", cast, url: castImageUrl(cast) });
  }, [location.search]);

  const show = useCallback((row) => {
    setCurrent(row);
    setMove("");
    setMovesError(null);
    setViewYaw(0);
  }, []);

  const finish = useCallback(async (snapshot, kind) => {
    writeStored(PENDING_KEY, null);
    setRunning(null);
    setJob(null);
    const result = snapshot.result || {};
    if (snapshot.status === "done" && result.success) {
      const rows = await loadModels();
      const stem = result.metadata?.stem;
      show(rows.find((r) => r.stem === stem) || rows[0] || null);
      if (kind === "moves") setMove(FIRST_MOVE);
    } else if (kind === "moves") {
      setMovesError(result.error || t("imageTo3d.movesFailed"));
    } else {
      setError(result.error || t("imageTo3d.failed"));
    }
  }, [loadModels, show, t]);

  // Each poll loop owns a token; starting another (or leaving) ends the old one.
  const poll = useCallback(async (jobId, kind) => {
    const token = {};
    pollingRef.current = token;
    let failures = 0;
    while (pollingRef.current === token) {
      let snapshot;
      try {
        snapshot = (await getJob(jobId, POLL_WAIT_S)).data;
        failures = 0;
      } catch (err) {
        if (pollingRef.current !== token) return;
        failures += 1;
        if (err.status !== 404 && failures < 5) {
          await new Promise((resolve) => setTimeout(resolve, 3000));
          continue;
        }
        writeStored(PENDING_KEY, null);
        setRunning(null);
        setJob(null);
        (kind === "moves" ? setMovesError : setError)(t("imageTo3d.lost", { message: err.message }));
        return;
      }
      if (pollingRef.current !== token) return;
      setJob(snapshot);
      if (snapshot.status === "done" || snapshot.status === "failed") {
        finish(snapshot, kind);
        return;
      }
    }
  }, [finish, t]);

  // A run started before the tab was left (or the page reloaded) is picked up again.
  useEffect(() => {
    const pending = readStored(PENDING_KEY);
    if (pending?.jobId) {
      const kind = pending.kind || "model";
      setRunning(kind);
      setJob({ status: "queued", job_id: pending.jobId, elapsed_s: 0 });
      poll(pending.jobId, kind);
    }
    return () => {
      pollingRef.current = null;
    };
  }, [poll]);

  const onFile = async (file) => {
    if (!file) return;
    setUploading(true);
    setError(null);
    try {
      const res = await uploadPhoto(file);
      setSource({ kind: "upload", url: res.data.url, name: res.data.name });
    } catch (err) {
      setError(t("imageTo3d.uploadFailed", { message: err.message }));
    } finally {
      setUploading(false);
    }
  };

  const openLibrary = async () => {
    setLibrary({ loading: true, items: [] });
    try {
      setLibrary({ loading: false, items: await loadRecentMedia("image") });
    } catch (err) {
      setLibrary({ loading: false, items: [], error: err.message });
    }
  };

  const run = async (newSeed) => {
    if (!source || running) return;
    const chosen = newSeed ? String(Math.floor(Math.random() * MAX_SEED)) : seed;
    if (newSeed) setSeed(chosen);
    const payload = {};
    if (chosen !== "") payload.seed = Number.parseInt(chosen, 10);
    if (source.kind === "cast") payload.cast = source.cast;
    else if (source.kind === "library") payload.document_id = source.documentId;
    else payload.image = source.url;
    setError(null);
    setRunning("model");
    try {
      const snapshot = (await startRun(payload)).data;
      writeStored(PENDING_KEY, { jobId: snapshot.job_id });
      setJob(snapshot);
      poll(snapshot.job_id, "model");
    } catch (err) {
      setRunning(null);
      setError(t("imageTo3d.startFailed", { message: err.message }));
    }
  };

  const movesInstall = useInstallThen({
    isReady: () => Boolean(capsRef.current?.moves?.installed),
    reload: loadCaps,
  });

  const makeMoves = async (stem) => {
    setMovesError(null);
    setRunning("moves");
    try {
      const snapshot = (await startMoves(stem)).data;
      writeStored(PENDING_KEY, { jobId: snapshot.job_id, kind: "moves" });
      setJob(snapshot);
      poll(snapshot.job_id, "moves");
    } catch (err) {
      setRunning(null);
      setMovesError(t("imageTo3d.startFailed", { message: err.message }));
      loadCaps();
    }
  };

  // The skeleton model is its own small download: the press fetches it, then goes on.
  const addMoves = () => {
    const { stem } = current;
    setMovesError(null);
    if (caps?.moves?.installed) {
      makeMoves(stem);
      return;
    }
    movesInstall.start(
      { kind: "image", name: caps?.moves?.install?.name || MOVES_PACK, body: { model_path: `comfy:${MOVES_PACK}` } },
      {
        then: () => makeMoves(stem),
        failed: (message) => setMovesError(message || t("imageTo3d.movesNotReady")),
      },
    );
  };

  const remove = async (row) => {
    if (!window.confirm(t("imageTo3d.deleteConfirm"))) return;
    try {
      await deleteModel(row.stem);
      const rows = await loadModels();
      if (current?.stem === row.stem) show(rows[0] || null);
    } catch (err) {
      setError(err.message);
    }
  };

  const measured = caps?.measured;
  const blocked = !caps?.available;
  const moves = (current?.urls?.glb_moves && current.moves) || [];

  // Make sits in the page header; a page shown without a header keeps it in the Picture card.
  const headerHasMake = usePageHasHeader();
  const makeButton = (
    <Button variant="contained" size="small" disabled={!source || running || blocked} onClick={() => run(false)}>
      {t("imageTo3d.make")}
    </Button>
  );
  // The panels were cards of their own on the old page; in a card frame they are plain sections.
  const cardBodySx = { p: 1, height: "100%", boxSizing: "border-box", overflow: "auto", display: "flex", flexDirection: "column", gap: 1.5 };

  const pictureCard = (
    <Box sx={cardBodySx}>
          <Box
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              onFile(e.dataTransfer.files?.[0]);
            }}
            sx={{
              border: 1, borderStyle: "dashed", borderColor: "divider", borderRadius: 1, minHeight: 200,
              display: "flex", alignItems: "center", justifyContent: "center", overflow: "hidden",
            }}
          >
            {uploading ? (
              <CircularProgress size={28} />
            ) : source ? (
              <Box component="img" src={source.url} alt={source.name || ""} sx={{ maxWidth: "100%", maxHeight: 260 }} />
            ) : (
              <Typography variant="body2" sx={{ color: "text.secondary", p: 2, textAlign: "center" }}>
                {t("imageTo3d.dropHere")}
              </Typography>
            )}
          </Box>
          <Stack direction="row" spacing={1}>
            <Button size="small" variant="outlined" onClick={() => fileRef.current?.click()}>{t("imageTo3d.upload")}</Button>
            <Button size="small" variant="outlined" onClick={openLibrary}>{t("imageTo3d.fromLibrary")}</Button>
            <input
              ref={fileRef}
              type="file"
              accept="image/*"
              hidden
              onChange={(e) => {
                onFile(e.target.files?.[0]);
                e.target.value = "";
              }}
            />
          </Stack>
          {source?.kind === "cast" && <Chip size="small" label={t("imageTo3d.fromCast")} sx={{ alignSelf: "flex-start" }} />}
          {library && (
            <Box sx={{ maxHeight: 220, overflow: "auto", display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 0.5 }}>
              {library.loading && <CircularProgress size={20} />}
              {library.error && <Typography variant="caption" color="error">{library.error}</Typography>}
              {library.items.map((doc) => (
                <CardActionArea
                  key={doc.id}
                  onClick={() => {
                    setSource({ kind: "library", documentId: doc.id, url: thumbnailUrl(doc, 640), name: doc.filename });
                    setLibrary(null);
                  }}
                >
                  <CardMedia component="img" image={thumbnailUrl(doc, 160)} alt={doc.filename} sx={{ aspectRatio: "1", objectFit: "cover" }} />
                </CardActionArea>
              ))}
            </Box>
          )}
          <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("imageTo3d.tip")}</Typography>
          <Stack direction="row" spacing={1} alignItems="center">
            <TextField
              size="small"
              label={t("imageTo3d.seed")}
              value={seed}
              onChange={(e) => setSeed(e.target.value.replace(/[^0-9]/g, ""))}
              placeholder={t("imageTo3d.seedRandom")}
              sx={{ width: 150 }}
            />
            {!headerHasMake && makeButton}
          </Stack>
          {measured && (
            <Typography variant="caption" sx={{ color: "text.secondary" }}>
              {t("imageTo3d.expected", {
                low: Math.round(measured.seconds[0] / 60 * 10) / 10,
                high: Math.round(measured.seconds[1] / 60 * 10) / 10,
                card: measured.card,
              })}
            </Typography>
          )}
          {running === "model" && (
            <Box>
              <LinearProgress />
              <Typography variant="caption" sx={{ color: "text.secondary" }}>
                {job?.status === "queued" ? t("imageTo3d.queued") : t("imageTo3d.running", { s: Math.round(job?.elapsed_s || 0) })}
              </Typography>
            </Box>
          )}
          {error && <Alert severity="error" onClose={() => setError(null)}>{error}</Alert>}
    </Box>
  );

  const viewerCard = (
    <Box sx={cardBodySx}>
          {current ? (
            <>
              {/* The viewer fills what the card leaves; orbiting it must not drag the card. */}
              <Box className="non-draggable" sx={{ position: "relative", flex: 1, minHeight: 160 }}>
                <Box sx={{ position: "absolute", inset: 0 }}>
                  <React.Suspense fallback={<LinearProgress />}>
                    <GlbViewer url={current.urls?.glb_moves || current.urls?.glb} clay={clay} turntable={turntable} move={move} viewYaw={viewYaw} viewKey={viewKey} height="100%" />
                  </React.Suspense>
                </Box>
              </Box>
              <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                <ToggleButtonGroup size="small" exclusive value={viewYaw} onChange={(e, v) => {
                    if (v !== null) setViewYaw(v);
                    setTurntable(false);
                    setViewKey((k) => k + 1);
                  }}>
                  <ToggleButton value={0}>{t("imageTo3d.front")}</ToggleButton>
                  <ToggleButton value={90}>{t("imageTo3d.side")}</ToggleButton>
                  <ToggleButton value={180}>{t("imageTo3d.back")}</ToggleButton>
                </ToggleButtonGroup>
                <FormControlLabel control={<Switch checked={clay} onChange={(e) => setClay(e.target.checked)} />} label={t("imageTo3d.clay")} />
                <FormControlLabel control={<Switch checked={turntable} onChange={(e) => setTurntable(e.target.checked)} />} label={t("imageTo3d.turntable")} />
                {moves.length > 0 ? (
                  <TextField
                    select
                    size="small"
                    label={t("imageTo3d.move")}
                    value={move}
                    onChange={(e) => setMove(e.target.value)}
                    slotProps={{ select: { displayEmpty: true }, inputLabel: { shrink: true } }}
                    sx={{ minWidth: 180 }}
                  >
                    <MenuItem value="">{t("imageTo3d.moveNone")}</MenuItem>
                    {moves.map(({ name }) => (
                      <MenuItem key={name} value={name}>{t(`imageTo3d.moves.${name}`, { defaultValue: name })}</MenuItem>
                    ))}
                  </TextField>
                ) : (
                  <Tooltip title={t("imageTo3d.addMovesHelp")}>
                    <span>
                      <Button
                        size="small"
                        variant="outlined"
                        startIcon={<DirectionsRunIcon />}
                        disabled={Boolean(running || movesInstall.waiting) || !caps}
                        onClick={addMoves}
                      >
                        {caps && !caps.moves?.installed
                          ? t("imageTo3d.addMovesInstall", { gb: caps.moves?.install?.download_gb ?? "" })
                          : t("imageTo3d.addMoves")}
                      </Button>
                    </span>
                  </Tooltip>
                )}
              </Stack>
              {(movesInstall.waiting || running === "moves") && (
                <Box>
                  <LinearProgress />
                  <Typography variant="caption" sx={{ color: "text.secondary" }}>
                    {movesInstall.waiting
                      ? t("imageTo3d.movesInstalling")
                      : job?.status === "queued"
                        ? t("imageTo3d.queued")
                        : t("imageTo3d.movesRunning", { s: Math.round(job?.elapsed_s || 0) })}
                  </Typography>
                </Box>
              )}
              {movesError && <Alert severity="warning" onClose={() => setMovesError(null)}>{movesError}</Alert>}
              <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                <Button size="small" startIcon={<DownloadIcon />} href={current.urls?.glb} download>
                  {t("imageTo3d.downloadGlb")}
                </Button>
                {current.urls?.glb_moves && (
                  <Button size="small" startIcon={<DownloadIcon />} href={current.urls.glb_moves} download>
                    {t("imageTo3d.downloadMoves")}
                  </Button>
                )}
                {current.urls?.glb_vertexcolor && (
                  <Button size="small" startIcon={<DownloadIcon />} href={current.urls.glb_vertexcolor} download>
                    {t("imageTo3d.downloadVc")}
                  </Button>
                )}
                {current.urls?.cutout_png && (
                  <Link href={current.urls.cutout_png} target="_blank" rel="noreferrer" variant="body2">
                    {t("imageTo3d.cutout")}
                  </Link>
                )}
                <Tooltip title={t("imageTo3d.anotherTakeHelp")}>
                  <span>
                    <Button size="small" startIcon={<CasinoIcon />} disabled={!source || running || blocked} onClick={() => run(true)}>
                      {t("imageTo3d.anotherTake")}
                    </Button>
                  </span>
                </Tooltip>
              </Stack>
              <Typography variant="caption" sx={{ color: "text.secondary" }}>
                {t("imageTo3d.facts", {
                  triangles: (current.triangles || 0).toLocaleString(),
                  seconds: current.seconds,
                  seed: current.seed,
                })}
              </Typography>
            </>
          ) : (
            <Box sx={{ flex: 1, minHeight: 160, display: "flex", alignItems: "center", justifyContent: "center" }}>
              <Typography variant="body2" sx={{ color: "text.secondary" }}>{t("imageTo3d.empty")}</Typography>
            </Box>
          )}
    </Box>
  );

  const modelsCard = (
    <Box sx={cardBodySx}>
          {models.length === 0 ? (
            <Typography variant="body2" sx={{ color: "text.secondary" }}>{t("imageTo3d.noModels")}</Typography>
          ) : (
          <Box sx={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(150px, 1fr))", gap: 1 }}>
            {models.map((row) => (
              <Card key={row.stem} variant="outlined" sx={{ position: "relative", outline: current?.stem === row.stem ? 2 : 0, outlineColor: "primary.main" }}>
                <CardActionArea onClick={() => show(row)}>
                  <CardMedia component="img" image={row.urls?.preview_png || row.urls?.clay_png} alt={row.stem} sx={{ aspectRatio: "1", objectFit: "cover" }} />
                  <Typography variant="caption" sx={{ px: 1, display: "block" }} noWrap>
                    {row.cast?.name || fullDateTime(row.created_at) || row.created_at}
                  </Typography>
                </CardActionArea>
                <Tooltip title={t("imageTo3d.delete")}>
                  <IconButton size="small" aria-label={t("imageTo3d.delete")} onClick={() => remove(row)} sx={{ position: "absolute", top: 2, right: 2, bgcolor: "background.paper" }}>
                    <CloseIcon fontSize="small" />
                  </IconButton>
                </Tooltip>
              </Card>
            ))}
          </Box>
          )}
    </Box>
  );

  return (
    <Box sx={{ p: 2, display: "flex", flexDirection: "column", gap: 2 }}>
      <Typography variant="body2" sx={{ color: "text.secondary" }}>{t("imageTo3d.intro")}</Typography>

      {!caps && !capsError && <LinearProgress aria-label={t("imageTo3d.loading")} />}
      {capsError && <Alert severity="error">{capsError}</Alert>}

      {caps && !caps.installed && (
        <Card variant="outlined" sx={{ p: 2 }}>
          <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1 }}>
            <ViewInArIcon color="action" />
            <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
              {caps.install?.name || "TRELLIS.2"}
            </Typography>
            {caps.install && (
              <Chip size="small" variant="outlined" label={`${caps.install.download_gb || caps.install.size_gb} GB`} />
            )}
          </Stack>
          <Typography variant="body2" sx={{ color: "text.secondary", mb: 1 }}>{caps.install?.description}</Typography>
          {(caps.notices || []).map((n) => (
            <Typography key={n.name} variant="caption" component="p" sx={{ color: "text.secondary", mb: 1 }}>
              {t("models.imageModels.licenceNotice", {
                model: n.model, licence: n.name, attribution: n.attribution || "", condition: n.condition || "",
              })}{" "}
              {n.url && <Link href={n.url} target="_blank" rel="noreferrer">{t("imageTo3d.readLicence")}</Link>}
            </Typography>
          ))}
          <Button variant="contained" size="small" onClick={() => setInstallOpen(true)}>{t("imageTo3d.install")}</Button>
        </Card>
      )}
      {caps && caps.installed && !caps.comfyui_up && (
        <Alert severity="warning" action={<Button size="small" href="/plugins">{t("imageTo3d.openPlugins")}</Button>}>
          {caps.reason}
        </Alert>
      )}

      <PagePrimaryAction>{makeButton}</PagePrimaryAction>
      <CardWorkspace
        boardKey="image-to-3d"
        cards={[
          { id: "picture", title: t("imageTo3d.picture"), layout: { x: 0, y: 0, w: 55, h: 56, minW: 30, minH: 24 }, body: pictureCard },
          { id: "viewer", title: t("imageTo3d.viewer"), layout: { x: 55, y: 0, w: 120, h: 86, minW: 40, minH: 30 }, body: viewerCard },
          { id: "models", title: t("imageTo3d.myModels"), layout: { x: 0, y: 56, w: 55, h: 30, minW: 30, minH: 16 }, body: modelsCard },
        ]}
      />

      <React.Suspense fallback={null}>
        {installOpen && (
          <ImageModelsModal
            open
            installModelId="trellis2-int8"
            onClose={() => {
              setInstallOpen(false);
              loadCaps();
            }}
            showMessage={(msg, severity) => {
              if (severity === "error") setError(msg);
            }}
          />
        )}
      </React.Suspense>
    </Box>
  );
};

export default ImageTo3DPage;
