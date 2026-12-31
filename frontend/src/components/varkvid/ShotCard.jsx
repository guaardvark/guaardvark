// One shot of a VarkVid plan. Closed, it is a storyboard row: a still, the words
// on screen and the narration. Open, it is the editor for that shot.

import React, { useEffect, useRef, useState } from "react";
import PropTypes from "prop-types";
import {
  Alert,
  Box,
  Button,
  Chip,
  FormControl,
  IconButton,
  MenuItem,
  Paper,
  Select,
  Stack,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import {
  ArrowDownward as DownIcon,
  ArrowUpward as UpIcon,
  Close as RemoveIcon,
  ExpandLess as CloseIcon,
  UploadFile as UploadIcon,
  WarningAmber as WarningIcon,
} from "@mui/icons-material";
import { addMedia, previewShot } from "../../api/varkvidService";
import ListenButton from "./ListenButton";
import useFileDropZone from "../../hooks/useFileDropZone";
import { HOLDS, LAYOUT_FIELDS, LAYOUTS, MEDIA_LAYOUTS, shotLine } from "./shared";

const PREVIEW_DELAY_MS = 500;

/** A still of the shot, redrawn a moment after its text stops changing. */
const ShotPreview = ({ shot, index, count, look, shape, banner, large, onClick, t }) => {
  const [url, setUrl] = useState(null);
  // Why the still on show is not the shot as it now stands, if it is not.
  const [reason, setReason] = useState(null);
  const shown = useRef(null);
  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const made = await previewShot({ shot, look, shape, index, count, banner }, controller.signal);
        if (controller.signal.aborted) {
          if (made.url) URL.revokeObjectURL(made.url);
          return;
        }
        if (made.url) {
          if (shown.current) URL.revokeObjectURL(shown.current);
          shown.current = made.url;
          setUrl(made.url);
          setReason(null);
        } else {
          // The last still stays, marked as out of date.
          setReason(made.code);
        }
      } catch {
        // Cancelled, or the server could not be reached: the last still stays.
      }
    }, PREVIEW_DELAY_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [shot, look, shape, index, count, banner]);
  useEffect(() => () => {
    if (shown.current) URL.revokeObjectURL(shown.current);
  }, []);
  const tall = shape === "tall";
  const width = large ? (tall ? 124 : 256) : tall ? 40 : 112;
  const why = reason && t(reason === "TOO_LONG" ? "varkvid.shot.previewTooLong" : "varkvid.shot.previewIncomplete");
  return (
    <Tooltip title={why || ""}>
      <Box
        onClick={onClick}
        sx={{
          position: "relative",
          flex: "0 0 auto",
          // Beside a taller column of fields the row would stretch the box and squash the still.
          alignSelf: "flex-start",
          width,
          aspectRatio: tall ? "9 / 16" : "16 / 9",
          borderRadius: 1,
          overflow: "hidden",
          bgcolor: "action.hover",
          cursor: onClick ? "pointer" : "default",
        }}
      >
        {url && (
          <Box
            component="img"
            src={url}
            alt={t("varkvid.shot.preview")}
            sx={{ width: "100%", height: "100%", objectFit: "contain", display: "block" }}
          />
        )}
        {reason && (
          <Box sx={{ position: "absolute", inset: 0, display: "flex", alignItems: "center", justifyContent: "center", p: 1, bgcolor: "rgba(0, 0, 0, 0.72)" }}>
            {large ? (
              <Typography variant="caption" sx={{ textAlign: "center", color: "warning.light", fontWeight: 600 }}>{why}</Typography>
            ) : (
              <WarningIcon fontSize="small" color="warning" />
            )}
          </Box>
        )}
      </Box>
    </Tooltip>
  );
};

ShotPreview.propTypes = {
  shot: PropTypes.object.isRequired,
  index: PropTypes.number.isRequired,
  count: PropTypes.number.isRequired,
  look: PropTypes.string,
  shape: PropTypes.string.isRequired,
  banner: PropTypes.object,
  large: PropTypes.bool,
  onClick: PropTypes.func,
  t: PropTypes.func.isRequired,
};

const iconSx = { p: 0.25, opacity: 0.6, "&:hover": { opacity: 1 } };

const ShotCard = React.memo(function ShotCard({
  shot, index, count, look, shape, banner, bothShapes = false, notes, problem, open, onToggle, onChange, onMove, onRemove, onError, onHear, hearState = "", t,
}) {
  const fields = LAYOUT_FIELDS[shot.template];
  const set = (name, value) => onChange(index, { ...shot, [name]: value });
  const mediaRef = useRef(null);
  const tallRef = useRef(null);
  // A file dropped on the shot makes it a picture or clip shot, whatever it was before.
  const keepMedia = async (file, forTall = false) => {
    if (!file) return;
    try {
      const { id, url, kind } = (await addMedia(file)).data;
      if (forTall) {
        onChange(index, { ...shot, media_tall: id });
        return;
      }
      const { media_tall: _old, ...rest } = shot;
      onChange(index, {
        ...rest,
        template: kind === "video" ? "clip" : "still",
        heading: shotLine(shot).slice(0, 70),
        media: id,
        media_url: url,
        media_kind: kind,
      });
    } catch (err) {
      onError(err.message);
    }
  };
  const onMedia = (forTall) => (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    keepMedia(file, forTall);
  };
  const drop = useFileDropZone({ onFiles: (files) => keepMedia(files[0]) });
  const toggle = () => onToggle(index);
  const flagged = Boolean(problem) || notes.length > 0;
  const problemText = problem && (
    problem.code === "missing" && problem.fields?.length
      ? t("varkvid.problems.missingFields", { fields: problem.fields.map((name) => t(`varkvid.fields.${name}`, { defaultValue: name })).join(", ") })
      : t(`varkvid.problems.${problem.code}`)
  );

  const tools = (
    <Stack direction="row" sx={{ alignItems: "center", flexShrink: 0 }} onClick={(e) => e.stopPropagation()}>
      {onHear && (
        <ListenButton
          label={t(shot.narration?.trim() ? "varkvid.hear.shot" : "varkvid.shot.noNarration")}
          state={hearState}
          disabled={!shot.narration?.trim()}
          onClick={() => onHear(index)}
          sx={{ mr: 0.5 }}
        />
      )}
      <Tooltip title={t("varkvid.shot.up")}>
        <span>
          <IconButton size="small" sx={iconSx} disabled={index === 0} onClick={() => onMove(index, -1)}>
            <UpIcon sx={{ fontSize: 16 }} />
          </IconButton>
        </span>
      </Tooltip>
      <Tooltip title={t("varkvid.shot.down")}>
        <span>
          <IconButton size="small" sx={iconSx} disabled={index === count - 1} onClick={() => onMove(index, 1)}>
            <DownIcon sx={{ fontSize: 16 }} />
          </IconButton>
        </span>
      </Tooltip>
      <Tooltip title={t("varkvid.shot.remove")}>
        <span>
          <IconButton size="small" sx={iconSx} disabled={count <= 2} onClick={() => onRemove(index)}>
            <RemoveIcon sx={{ fontSize: 16 }} />
          </IconButton>
        </span>
      </Tooltip>
    </Stack>
  );

  return (
    <Paper
      variant="outlined"
      data-shot={index}
      {...drop.dropProps}
      sx={{
        p: 1,
        ...(drop.isDragActive && { outline: "2px dashed", outlineColor: "primary.main", outlineOffset: -2 }),
        flexShrink: 0,
        borderColor: problem ? "error.main" : open ? "primary.main" : undefined,
        "&:hover": open ? undefined : { borderColor: "text.disabled" },
      }}
    >
      <Box sx={{ display: "flex", gap: 1.25, alignItems: "flex-start", flexWrap: open ? "wrap" : "nowrap" }}>
        <ShotPreview shot={shot} index={index} count={count} look={look} shape={shape} banner={banner} large={open} onClick={toggle} t={t} />
        {open ? (
          <Stack spacing={1} sx={{ flex: "1 1 260px", minWidth: 0 }}>
            <Stack direction="row" spacing={1} useFlexGap sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 0.5 }}>
              <Typography variant="overline" noWrap sx={{ lineHeight: 1.6, color: "text.secondary" }}>
                {t("varkvid.shot.number", { number: index + 1, count })}
              </Typography>
              {fields ? (
                <FormControl size="small" sx={{ minWidth: 130 }}>
                  <Select
                    value={shot.template}
                    onChange={(e) => onChange(index, { ...shot, template: e.target.value })}
                    inputProps={{ "aria-label": t("varkvid.shot.layout") }}
                    sx={{ fontSize: "0.8rem", "& .MuiSelect-select": { py: 0.5 } }}
                  >
                    {(shot.template === "chart" ? [...LAYOUTS, "chart"] : LAYOUTS).map((name) => (
                      <MenuItem key={name} value={name}>{t(`varkvid.layouts.${name}`)}</MenuItem>
                    ))}
                  </Select>
                </FormControl>
              ) : (
                <Chip size="small" variant="outlined" label={t(`varkvid.layouts.${shot.template}`, { defaultValue: shot.template })} />
              )}
              <Box sx={{ flexGrow: 1 }} />
              {tools}
              <Tooltip title={t("varkvid.shot.close")}>
                <IconButton size="small" sx={iconSx} onClick={toggle}>
                  <CloseIcon sx={{ fontSize: 18 }} />
                </IconButton>
              </Tooltip>
            </Stack>
            {MEDIA_LAYOUTS.has(shot.template) && (
              <Stack direction="row" spacing={1} useFlexGap sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 0.5 }}>
                <input
                  ref={mediaRef}
                  type="file"
                  hidden
                  accept={shot.template === "still" ? "image/*" : "video/*"}
                  onChange={onMedia(false)}
                />
                <Button size="small" startIcon={<UploadIcon />} onClick={() => mediaRef.current?.click()} sx={{ textTransform: "none", whiteSpace: "nowrap" }}>
                  {t(shot.template === "still" ? "varkvid.shot.choosePicture" : "varkvid.shot.chooseClip")}
                </Button>
                {bothShapes && shot.media && (
                  <>
                    <input
                      ref={tallRef}
                      type="file"
                      hidden
                      accept={shot.template === "still" ? "image/*" : "video/*"}
                      onChange={onMedia(true)}
                    />
                    <Tooltip describeChild title={t("varkvid.shot.tallHelp")}>
                      <Button size="small" onClick={() => tallRef.current?.click()} sx={{ textTransform: "none", whiteSpace: "nowrap" }}>
                        {t(shot.media_tall ? "varkvid.shot.tallChange" : "varkvid.shot.tallChoose")}
                      </Button>
                    </Tooltip>
                  </>
                )}
                {shot.media_url && (
                  <Box
                    component={shot.media_kind === "video" ? "video" : "img"}
                    src={shot.media_url}
                    alt=""
                    sx={{ height: 48, borderRadius: 0.5 }}
                  />
                )}
              </Stack>
            )}
            <TextField
              size="small"
              multiline
              minRows={2}
              label={t("varkvid.shot.narration")}
              value={shot.narration || ""}
              onChange={(e) => set("narration", e.target.value)}
            />
            <TextField
              select
              size="small"
              label={t("varkvid.shot.hold")}
              helperText={t("varkvid.shot.holdHelp")}
              value={shot.hold || 0}
              onChange={(e) => set("hold", Number(e.target.value))}
              sx={{ maxWidth: 260 }}
            >
              {[...new Set([...HOLDS, shot.hold || 0])].sort((a, b) => a - b).map((n) => (
                <MenuItem key={n} value={n}>{n ? t("varkvid.shot.holdSeconds", { count: n }) : t("varkvid.shot.holdNone")}</MenuItem>
              ))}
            </TextField>
            {(fields || []).map(([name, limit, isList]) => (
              <TextField
                key={name}
                size="small"
                multiline={Boolean(isList)}
                minRows={isList ? 2 : 1}
                label={t(`varkvid.fields.${name}`)}
                value={isList ? (shot[name] || []).join("\n") : shot[name] || ""}
                helperText={isList ? t("varkvid.shot.onePerLine") : undefined}
                slotProps={isList ? undefined : { htmlInput: { maxLength: limit } }}
                onChange={(e) => set(name, isList ? e.target.value.split("\n") : e.target.value)}
                onBlur={isList ? () => set(name, (shot[name] || []).map((s) => s.trim()).filter(Boolean)) : undefined}
              />
            ))}
          </Stack>
        ) : (
          <Box
            onClick={toggle}
            role="button"
            tabIndex={0}
            aria-label={t("varkvid.shot.edit", { number: index + 1 })}
            onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), toggle())}
            sx={{ flex: 1, minWidth: 0, cursor: "pointer", alignSelf: "stretch" }}
          >
            <Stack direction="row" spacing={0.75} sx={{ alignItems: "center" }}>
              <Typography variant="overline" noWrap sx={{ lineHeight: 1.5, color: "text.secondary", flexGrow: 1, minWidth: 0 }}>
                {index + 1} · {t(`varkvid.layouts.${shot.template}`, { defaultValue: shot.template })}
              </Typography>
              {flagged && <WarningIcon sx={{ fontSize: 16 }} color={problem ? "error" : "warning"} />}
              {tools}
            </Stack>
            <Typography variant="body2" noWrap sx={{ fontWeight: 600 }}>
              {shotLine(shot) || <Box component="span" sx={{ color: "text.disabled", fontWeight: 400 }}>{t("varkvid.shot.noWords")}</Box>}
            </Typography>
            <Typography
              variant="caption"
              sx={{ color: "text.secondary", display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical", overflow: "hidden", lineHeight: 1.35 }}
            >
              {shot.narration || t("varkvid.shot.noNarration")}
            </Typography>
          </Box>
        )}
      </Box>
      {problem && <Alert severity="error" sx={{ mt: 1, py: 0 }}>{problemText}</Alert>}
      {(open || !problem) && notes.length > 0 && (
        <Stack direction="row" spacing={1} useFlexGap sx={{ flexWrap: "wrap", mt: 0.75 }}>
          {notes.map((note, i) => (
            <Chip
              key={i}
              size="small"
              color={note.level === "check" ? "warning" : "default"}
              variant="outlined"
              label={t(`varkvid.notes.${note.code}`, { value: note.value, defaultValue: note.code })}
            />
          ))}
        </Stack>
      )}
    </Paper>
  );
});

ShotCard.propTypes = {
  shot: PropTypes.object.isRequired,
  index: PropTypes.number.isRequired,
  count: PropTypes.number.isRequired,
  look: PropTypes.string,
  shape: PropTypes.string.isRequired,
  banner: PropTypes.object,
  // Both shapes are being made, so a shot may hold a second file for the tall one.
  bothShapes: PropTypes.bool,
  notes: PropTypes.array.isRequired,
  problem: PropTypes.object,
  open: PropTypes.bool,
  onToggle: PropTypes.func.isRequired,
  onChange: PropTypes.func.isRequired,
  onMove: PropTypes.func.isRequired,
  onRemove: PropTypes.func.isRequired,
  onError: PropTypes.func.isRequired,
  // (index) => reads the shot's narration aloud in the voices chosen now.
  onHear: PropTypes.func,
  hearState: PropTypes.string,
  t: PropTypes.func.isRequired,
};

export default ShotCard;
