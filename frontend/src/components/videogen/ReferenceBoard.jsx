// frontend/src/components/videogen/ReferenceBoard.jsx
//
// The References input of the Video Generator: rows of pictures, clips and
// audio for a model that declares ref2v, sized from its ref_limits. Each tile
// shows the tag the prompt can name it by, a role in plain words and a name;
// names typed here are matched in the prompt when it is compiled. Files come
// from the library (MediaPickerDialog), a drop on the row, or an upload; all
// three end as Documents in Files. The audio row also takes a saved voice:
// the consented clip from Audio Studio's voice references, by its path.
//
// `onChange` must accept an updater function (a useState setter does): the
// clip probe resolves after the board may have changed again.

import React, { useCallback, useState } from "react";
import { Link as RouterLink } from "react-router-dom";
import axios from "axios";
import {
  Box,
  CircularProgress,
  FormControl,
  IconButton,
  InputLabel,
  Link,
  Menu,
  MenuItem,
  Paper,
  Select,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import {
  Close as CloseIcon,
  ChevronLeft as ChevronLeftIcon,
  ChevronRight as ChevronRightIcon,
  GraphicEq as AudioIcon,
} from "@mui/icons-material";
import { ActionButton, Cluster, Hint, Line } from "../settings/ui";
import MediaPickerDialog from "../common/MediaPickerDialog";
import FileDropOverlay from "../chat/FileDropOverlay";
import useFileDropZone from "../../hooks/useFileDropZone";
import { kindForFile, uploadDroppedMedia } from "../videoeditor/useExternalDrop";
import { Trans, useUiTranslation, translate } from "../../i18n";
import { fetchSavedVoiceClips } from "./videoGenPage";
import {
  KIND_OF_ROW,
  REF_KINDS,
  roleOptions,
  rowLabel,
  boardFileCount,
  boardNames,
  boardTags,
  clipFramesAllowed,
  defaultClipAudio,
  entryFromDocument,
  entryFromSavedVoice,
  roomInRow,
} from "./referenceBoardModel";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";

const rowHelp = () => ({
  images: translate("video.referenceBoard.help.images"),
  videos: translate("video.referenceBoard.help.videos"),
  audios: translate("video.referenceBoard.help.audios"),
});

/** A row's contents in a sentence: "pictures", "clips", "audio". */
const rowNames = (row) => ({
  images: translate("video.referenceBoard.rowNames.images"),
  videos: translate("video.referenceBoard.rowNames.videos"),
  audios: translate("video.referenceBoard.rowNames.audios"),
})[row];

const TagChip = ({ tag, onInsert }) => {
  const { t } = useUiTranslation();
  return (
    <Tooltip title={t("video.referenceBoard.insertTag")}>
      <Box
        component="button"
        type="button"
        onClick={() => onInsert?.(tag)}
        sx={(theme) => ({
          border: 0,
          cursor: "pointer",
          font: "inherit",
          fontSize: "0.7rem",
          fontFamily: "monospace",
          px: 0.75,
          py: 0.25,
          borderRadius: "6px",
          color: theme.palette.primary.light,
          bgcolor: theme.palette.action.hover,
          "&:hover": { bgcolor: theme.palette.action.selected },
        })}
      >
        {tag}
      </Box>
    </Tooltip>
  );
};

const Preview = ({ entry, row }) => {
  const sx = { width: "100%", height: 96, objectFit: "cover", display: "block", bgcolor: "action.hover" };
  if (row === "images") {
    return <Box component="img" src={entry.thumbnailUrl || entry.previewUrl} alt={entry.fileName} sx={sx} />;
  }
  if (row === "videos") {
    return (
      <Box
        component="video"
        src={entry.previewUrl}
        poster={entry.thumbnailUrl || undefined}
        muted
        preload="metadata"
        controls
        sx={sx}
      />
    );
  }
  return (
    <Box sx={{ ...sx, height: "auto", p: 1, display: "flex", flexDirection: "column", gap: 0.5, alignItems: "center" }}>
      <AudioIcon sx={{ color: "#9c27b0" }} />
      <Box component="audio" src={entry.previewUrl} controls preload="none" sx={{ width: "100%", height: 28 }} />
    </Box>
  );
};

const ReferenceTile = ({ row, entry, index, count, tags, names, limits, readS, onPatch, onMove, onRemove, onInsertTag, onPickSoundtrack }) => {
  const { t } = useUiTranslation();
  const tag = tags[entry.key];
  const soundTag = tags[`${entry.key}:audio`];
  const shortest = limits?.video_seconds?.[0];
  const tooShort = row === "videos" && shortest && entry.durationS != null && entry.durationS < shortest;
  const separate = typeof entry.audio === "object" && entry.audio !== null;
  return (
    <Paper variant="outlined" sx={{ width: 208, overflow: "hidden", display: "flex", flexDirection: "column" }}>
      <Preview entry={entry} row={row} />
      <Box sx={{ p: 1, display: "flex", flexDirection: "column", gap: 0.75 }}>
        <Box sx={{ display: "flex", alignItems: "center", gap: 0.5 }}>
          <TagChip tag={tag} onInsert={onInsertTag} />
          <Typography
            variant="caption"
            noWrap
            title={entry.fileName}
            sx={{ color: "text.secondary", flex: 1, minWidth: 0 }}
          >
            {entry.fileName}
          </Typography>
        </Box>
        <FormControl size="small" fullWidth>
          <InputLabel>{t("video.referenceBoard.useItTo")}</InputLabel>
          <Select
            value={entry.role}
            label={t("video.referenceBoard.useItTo")}
            onChange={(e) => onPatch(row === "videos" && !entry.audioPicked
              ? { role: e.target.value, audio: defaultClipAudio(e.target.value) }
              : { role: e.target.value })}
          >
            {roleOptions()[row].map((o) => (
              <MenuItem key={o.value} value={o.value}>{o.label}</MenuItem>
            ))}
          </Select>
        </FormControl>
        {row !== "audios" && entry.role !== "first_frame" && (
          <TextField
            size="small"
            label={t("video.referenceBoard.whoOrWhat")}
            placeholder={row === "images" ? t("video.referenceBoard.whoOrWhatExample") : t("video.referenceBoard.optional")}
            value={entry.name}
            onChange={(e) => onPatch({ name: e.target.value })}
          />
        )}
        {row === "images" && entry.role === "detail" && (
          <TextField
            size="small"
            label={t("video.referenceBoard.whichDetail")}
            placeholder={t("video.referenceBoard.whichDetailExample")}
            value={entry.note}
            onChange={(e) => onPatch({ note: e.target.value })}
          />
        )}
        {row === "audios" && entry.role === "voice" && (
          <TextField
            size="small"
            label={t("video.referenceBoard.whoseVoice")}
            placeholder={names[0] ? t("video.referenceBoard.forExample", { name: names[0] }) : t("video.referenceBoard.whoseVoiceHint")}
            value={entry.speaker}
            onChange={(e) => onPatch({ speaker: e.target.value })}
            helperText={names.length && entry.speaker && !names.some((n) => n.toLowerCase() === entry.speaker.trim().toLowerCase())
              ? t("video.referenceBoard.notOnBoard", { names: names.join(", ") }) : undefined}
          />
        )}
        {row === "videos" && (
          <>
            <FormControl size="small" fullWidth>
              <InputLabel>{t("video.referenceBoard.sound")}</InputLabel>
              <Select
                label={t("video.referenceBoard.sound")}
                value={separate ? "separate" : entry.audio || "own"}
                onChange={(e) => {
                  if (e.target.value === "separate") onPickSoundtrack();
                  else onPatch({ audio: e.target.value, audioPicked: true });
                }}
              >
                <MenuItem value="own">{t("video.referenceBoard.ownSound")}</MenuItem>
                <MenuItem value="none">{t("video.referenceBoard.noSound")}</MenuItem>
                <MenuItem value="separate">{separate ? t("video.referenceBoard.track", { file: entry.audio.fileName }) : t("video.referenceBoard.separateTrack")}</MenuItem>
              </Select>
            </FormControl>
            <Hint>
              {entry.durationS != null ? `${entry.durationS.toFixed(1)} s` : t("video.referenceBoard.lengthUnknown")}
              {entry.audio === "own" && entry.hasAudio === false ? ` · ${t("video.referenceBoard.clipHasNoSound")}` : ""}
              {soundTag ? ` · ${t("video.referenceBoard.itsSoundIs", { tag: soundTag })}` : ""}
              {readS && entry.durationS != null && entry.durationS > readS + 0.05
                ? ` · ${t("video.referenceBoard.modelReadsFirst", { seconds: readS.toFixed(1) })}` : ""}
            </Hint>
            {tooShort && <Typography variant="caption" color="error">{t("video.referenceBoard.clipsNeedAtLeast", { shortest })}</Typography>}
          </>
        )}
        <Box sx={{ display: "flex", alignItems: "center" }}>
          <Tooltip title={t("video.referenceBoard.earlier")}>
            <span>
              <IconButton size="small" disabled={index === 0} onClick={() => onMove(-1)} aria-label={t("video.referenceBoard.moveEarlier")}>
                <ChevronLeftIcon fontSize="small" />
              </IconButton>
            </span>
          </Tooltip>
          <Tooltip title={t("video.referenceBoard.later")}>
            <span>
              <IconButton size="small" disabled={index === count - 1} onClick={() => onMove(1)} aria-label={t("video.referenceBoard.moveLater")}>
                <ChevronRightIcon fontSize="small" />
              </IconButton>
            </span>
          </Tooltip>
          <Box sx={{ flex: 1 }} />
          <Tooltip title={t("video.referenceBoard.remove")}>
            <IconButton size="small" onClick={onRemove} aria-label={t("video.referenceBoard.removeReference")}>
              <CloseIcon fontSize="small" />
            </IconButton>
          </Tooltip>
        </Box>
      </Box>
    </Paper>
  );
};

/** The audio row's second source: a menu of the saved voices, read when it opens. */
const SavedVoiceButton = ({ onPick, onError }) => {
  const { t } = useUiTranslation();
  const [anchor, setAnchor] = useState(null);
  const [voices, setVoices] = useState(null); // null while loading
  const open = (event) => {
    setAnchor(event.currentTarget);
    setVoices(null);
    fetchSavedVoiceClips()
      .then(setVoices)
      .catch((e) => {
        setAnchor(null);
        onError?.(t("video.referenceBoard.savedVoicesFailed", { reason: e.message }));
      });
  };
  const close = () => setAnchor(null);
  return (
    <>
      <ActionButton tooltip={t("video.referenceBoard.savedVoiceTooltip")} onClick={open}>
        {t("video.referenceBoard.savedVoice")}
      </ActionButton>
      <Menu anchorEl={anchor} open={!!anchor} onClose={close}>
        {voices === null && <Box sx={{ px: 2, py: 0.5 }}><CircularProgress size={16} /></Box>}
        {voices?.length === 0 && (
          <Typography variant="body2" sx={{ px: 2, py: 0.5, maxWidth: 280 }}>
            <Trans
              i18nKey="video.referenceBoard.noSavedVoices"
              components={{ studio: <Link component={RouterLink} to="/audio" /> }}
            />
          </Typography>
        )}
        {(voices || []).map((clip) => (
          <MenuItem key={clip.voice_id} onClick={() => { close(); onPick(clip); }}>
            {clip.display_name || clip.filename}
          </MenuItem>
        ))}
      </Menu>
    </>
  );
};

const ReferenceRow = ({ row, board, limits, readS, tags, names, onAdd, onUpdate, onOpenPicker, onInsertTag, onError, uploading }) => {
  const { t } = useUiTranslation();
  const kind = KIND_OF_ROW[row];
  const entries = board[row] || [];
  const cap = limits?.[row];
  const room = roomInRow(board, row, limits);
  const drop = useFileDropZone({
    enabled: room > 0 && !uploading,
    onFiles: (files) => {
      const fit = files.filter((f) => kindForFile(f.name, "") === kind);
      if (fit.length < files.length) onError?.(t("video.referenceBoard.onlyThisRow", { rows: rowNames(row) }));
      if (fit.length) onAdd(row, fit.slice(0, room));
    },
  });
  const patch = (key, change) => onUpdate((b) => ({ ...b, [row]: b[row].map((e) => (e.key === key ? { ...e, ...change } : e)) }));
  const move = (i, delta) => onUpdate((b) => {
    const next = [...b[row]];
    const [item] = next.splice(i, 1);
    next.splice(i + delta, 0, item);
    return { ...b, [row]: next };
  });
  const remove = (key) => onUpdate((b) => ({ ...b, [row]: b[row].filter((e) => e.key !== key) }));

  return (
    <Cluster label={`${rowLabel(row)} ${entries.length}${cap != null ? `/${cap}` : ""}`} help={rowHelp()[row]}>
      <Box {...drop.dropProps} sx={{ position: "relative", display: "flex", gap: 1, flexWrap: "wrap", alignItems: "stretch" }}>
        <FileDropOverlay active={drop.isDragActive} label={t("video.referenceBoard.dropHere", { rows: rowNames(row) })} compact />
        {entries.map((entry, i) => (
          <ReferenceTile
            key={entry.key}
            row={row}
            entry={entry}
            index={i}
            count={entries.length}
            tags={tags}
            names={names}
            limits={limits}
            readS={readS}
            onPatch={(change) => patch(entry.key, change)}
            onMove={(delta) => move(i, delta)}
            onRemove={() => remove(entry.key)}
            onInsertTag={onInsertTag}
            onPickSoundtrack={() => onOpenPicker({ row: "audios", soundtrackFor: entry.key, max: 1 })}
          />
        ))}
        {room > 0 && (
          <Box
            sx={{
              // The audio row's two buttons stay on one line, so the box
              // widens instead of growing taller.
              width: row === "audios" ? "auto" : 208,
              minWidth: 208,
              minHeight: entries.length ? 96 : 64,
              border: "2px dashed",
              borderColor: "divider",
              borderRadius: "8px",
              p: 1.5,
              display: "flex",
              flexDirection: "column",
              justifyContent: "center",
              gap: 1,
            }}
          >
            <Hint>{t("video.referenceBoard.dropHereOr", { rows: rowNames(row) })}</Hint>
            <Line sx={{ flexWrap: "nowrap" }}>
              <ActionButton loading={uploading} onClick={() => onOpenPicker({ row, max: room })}>
                {t("video.common.addFromFiles")}
              </ActionButton>
              {row === "audios" && (
                <SavedVoiceButton
                  onError={onError}
                  onPick={(clip) => onUpdate((b) => (roomInRow(b, "audios", limits) > 0
                    ? { ...b, audios: [...b.audios, entryFromSavedVoice(clip)] }
                    : b))}
                />
              )}
            </Line>
          </Box>
        )}
      </Box>
    </Cluster>
  );
};

/**
 * @param {object} [fit] {budget, renderFrames, width, height, fps}: the card's
 *   measured board budget (tier_defaults.ref_token_budget) and the render's
 *   length and size, so each clip shows how much of it the model reads.
 */
const ReferenceBoard = ({ value, onChange, limits, fit, onInsertTag, onError }) => {
  const { t } = useUiTranslation();
  const [picker, setPicker] = useState(null); // {row, max, soundtrackFor?}
  const [uploadingRow, setUploadingRow] = useState(null);
  const board = value || { images: [], videos: [], audios: [] };
  const tags = boardTags(board);
  const names = boardNames(board);
  const longest = limits?.video_seconds?.[1] ?? null;
  const shareFrames = clipFramesAllowed(fit?.budget, fit?.renderFrames, fit?.width, fit?.height,
    board.images.length, board.videos.length);
  const share = shareFrames == null ? null : shareFrames / (fit?.fps || 24);
  const readS = [longest, share].filter((x) => x != null && x > 0).reduce((a, b) => Math.min(a, b), Infinity);

  // Length and sound of each new clip, so the tags and the 2 s floor are right
  // before anything is queued.
  const probeClips = useCallback((entries) => {
    entries.forEach(async (entry) => {
      try {
        const res = await axios.post(`${API_BASE}/batch-video/references/probe`, { ref: entry.ref, kind: "video" });
        const info = res.data?.data || {};
        onChange((b) => ({
          ...b,
          videos: b.videos.map((v) => (v.key === entry.key
            ? { ...v, durationS: info.duration_s ?? null, hasAudio: info.has_audio ?? null }
            : v)),
        }));
      } catch (e) {
        onError?.(e.response?.data?.error?.message || e.response?.data?.message || t("video.referenceBoard.couldNotRead", { file: entry.fileName }));
      }
    });
  }, [onChange, onError]);

  const addDocuments = useCallback((row, docs) => {
    const entries = docs.map((d) => entryFromDocument(d, row));
    onChange((b) => ({ ...b, [row]: [...b[row], ...entries].slice(0, (b[row].length + roomInRow(b, row, limits))) }));
    if (row === "videos") probeClips(entries);
  }, [onChange, limits, probeClips]);

  const addFiles = useCallback(async (row, files) => {
    setUploadingRow(row);
    try {
      const docs = await uploadDroppedMedia(files, { http: axios });
      addDocuments(row, docs.filter((d) => d.kind === KIND_OF_ROW[row]));
    } catch (e) {
      onError?.(e.response?.data?.error?.message || e.message || t("video.referenceBoard.uploadFailed"));
    } finally {
      setUploadingRow(null);
    }
  }, [addDocuments, onError]);

  const handlePick = (docs) => {
    if (!picker || !docs.length) return;
    if (picker.soundtrackFor) {
      const doc = docs[0];
      onChange((b) => ({
        ...b,
        videos: b.videos.map((v) => (v.key === picker.soundtrackFor
          ? { ...v, audio: { ref: String(doc.id), fileName: doc.filename }, audioPicked: true }
          : v)),
      }));
      return;
    }
    addDocuments(picker.row, docs);
  };

  return (
    <Box sx={{ display: "flex", flexDirection: "column", gap: 1.5 }}>
      {REF_KINDS.map((row) => (
        <ReferenceRow
          key={row}
          row={row}
          board={board}
          limits={limits}
          readS={Number.isFinite(readS) ? readS : null}
          tags={tags}
          names={names}
          onAdd={addFiles}
          onUpdate={onChange}
          onOpenPicker={setPicker}
          onInsertTag={onInsertTag}
          onError={onError}
          uploading={uploadingRow === row}
        />
      ))}
      {limits?.files != null && (
        <Hint>{t("video.referenceBoard.fileCount", { used: boardFileCount(board), total: limits.files })}</Hint>
      )}
      <MediaPickerDialog
        open={!!picker}
        kind={picker ? KIND_OF_ROW[picker.row] : "image"}
        max={picker?.max || 1}
        title={picker?.soundtrackFor ? t("video.referenceBoard.chooseSoundtrack") : undefined}
        onPick={handlePick}
        onClose={() => setPicker(null)}
      />
    </Box>
  );
};

export default ReferenceBoard;
