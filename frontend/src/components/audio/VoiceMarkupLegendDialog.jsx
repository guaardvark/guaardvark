import React, { useState } from "react";
import PropTypes from "prop-types";
import {
  Box,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Divider,
  Paper,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Typography,
} from "@mui/material";
import { ContentCopy as CopyIcon, PlaylistAdd as InsertIcon } from "@mui/icons-material";
import {
  EXAMPLE_VOICE_SCRIPT,
  TURBO_REACTION_TAGS,
  VOICE_EMOTION_ORDER,
  VOICE_EMOTION_PRESETS,
} from "../../utils/voiceMarkup";
import { useUiTranslation } from "../../i18n";

const VoiceMarkupLegendDialog = ({ open, onClose, onInsertExample }) => {
  const { t } = useUiTranslation();
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(EXAMPLE_VOICE_SCRIPT);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch (_) {
      /* clipboard blocked in insecure context */
    }
  };

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth scroll="paper">
      <DialogTitle sx={{ fontWeight: "bold" }}>
        {t("audio.voice.legendTitle")}
      </DialogTitle>
      <DialogContent dividers>
        <Stack spacing={3}>
          <Typography variant="body2" sx={{ color: "text.secondary" }}>
            {t("audio.voice.legendIntro")}
          </Typography>

          {/* Engine Compatibility Matrix */}
          <Box>
            <Typography variant="subtitle2" sx={{ fontWeight: "bold", mb: 1 }}>
              {t("audio.voice.legendMatrixTitle")}
            </Typography>
            <Table size="small">
              <TableHead>
                <TableRow>
                  <TableCell><b>Feature</b></TableCell>
                  <TableCell><b>Chatterbox Standard / Multilingual</b></TableCell>
                  <TableCell><b>Chatterbox Turbo (Optional)</b></TableCell>
                  <TableCell><b>Kokoro</b></TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                <TableRow>
                  <TableCell>Voice Cloning</TableCell>
                  <TableCell>Yes (any clip length)</TableCell>
                  <TableCell>Yes (&gt; 5s clip required)</TableCell>
                  <TableCell>No (built-in voices)</TableCell>
                </TableRow>
                <TableRow>
                  <TableCell>Pauses &amp; Blank Lines</TableCell>
                  <TableCell>Yes</TableCell>
                  <TableCell>Yes</TableCell>
                  <TableCell>Yes</TableCell>
                </TableRow>
                <TableRow>
                  <TableCell>Emotion / Yell / Intensity</TableCell>
                  <TableCell>Yes (global &amp; inline per-line)</TableCell>
                  <TableCell>Filtered (model ignores CFG/intensity)</TableCell>
                  <TableCell>Filtered cleanly</TableCell>
                </TableRow>
                <TableRow>
                  <TableCell>Vocal Reactions ([laugh], [sigh], ...)</TableCell>
                  <TableCell>Filtered cleanly</TableCell>
                  <TableCell>Yes (native sound tokens)</TableCell>
                  <TableCell>Filtered cleanly</TableCell>
                </TableRow>
              </TableBody>
            </Table>
          </Box>

          <Divider />

          {/* 1. Pauses */}
          <Box>
            <Typography variant="subtitle2" sx={{ fontWeight: "bold", mb: 0.75 }}>
              1. Pauses &amp; Breathing
            </Typography>
            <Stack spacing={0.5}>
              <Typography variant="body2">
                <code>[pause 1.5s]</code> or <code>[pause 500ms]</code> or <code>[break 2s]</code> — inserts exact silence (0.05s to 30s) with click-free edge fades.
              </Typography>
              <Typography variant="body2">
                <b>Blank lines (double Enter)</b> — automatically insert a natural <b>0.45s</b> breath pause between paragraphs.
              </Typography>
              <Typography variant="body2" sx={{ color: "text.secondary" }}>
                Tip: Commas, dashes (<code>—</code>), and ellipses (<code>...</code>) also add natural micro-hesitations inside a sentence.
              </Typography>
            </Stack>
          </Box>

          {/* 2. Emotions & Yelling */}
          <Box>
            <Typography variant="subtitle2" sx={{ fontWeight: "bold", mb: 0.75 }}>
              2. Emotions, Acting &amp; Yelling (Standard / Multilingual)
            </Typography>
            <Typography variant="body2" sx={{ mb: 1 }}>
              Wrap a line with <code>[tag]...[/tag]</code> to shift delivery just for that line, or write <code>[tone: angry]</code> to switch forward until <code>[tone: reset]</code>.
            </Typography>
            <Table size="small">
              <TableHead>
                <TableRow>
                  <TableCell><b>Tag</b></TableCell>
                  <TableCell><b>Aliases</b></TableCell>
                  <TableCell><b>Intensity / Pacing / Temp</b></TableCell>
                  <TableCell><b>Delivery Feel</b></TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {VOICE_EMOTION_ORDER.map((key) => {
                  const p = VOICE_EMOTION_PRESETS[key];
                  const aliases = {
                    calm: "soft, whisper",
                    sad: "somber",
                    happy: "excited",
                    yell: "shout, scream",
                  }[key] || "—";
                  return (
                    <TableRow key={key}>
                      <TableCell><code>[{key}]</code></TableCell>
                      <TableCell>{aliases}</TableCell>
                      <TableCell sx={{ fontFamily: "monospace", fontSize: "0.75rem" }}>
                        {p.exaggeration.toFixed(2)} / {p.cfg_weight.toFixed(2)} / {p.temperature.toFixed(2)}
                      </TableCell>
                      <TableCell>{p.note}</TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </Box>

          {/* 3. Fine-Tuning Overrides */}
          <Box>
            <Typography variant="subtitle2" sx={{ fontWeight: "bold", mb: 0.75 }}>
              3. Fine-Tuning Inline Overrides
            </Typography>
            <Stack spacing={0.5}>
              <Typography variant="body2">
                <code>[intensity 1.35]...[/intensity]</code> (or <code>[exaggeration 1.35]</code>) — override emotional energy from <code>0.0</code> to <code>2.0</code>. Above <code>1.5</code> can speed up or distort long sentences; <code>0.2–1.45</code> is the sweet spot.
              </Typography>
              <Typography variant="body2">
                <code>[pace 0.30]...[/pace]</code> (or <code>[cfg 0.30]</code>) — voice adherence &amp; cadence from <code>0.0</code> to <code>1.0</code>. Lower values slow down and dramatize; higher values match your reference clip&apos;s natural speed closely.
              </Typography>
              <Typography variant="body2">
                <code>\[tag]</code> — backslash escapes brackets so a tag is spoken literally instead of parsed.
              </Typography>
            </Stack>
          </Box>

          {/* 4. Vocal Reactions (Turbo) */}
          <Box>
            <Typography variant="subtitle2" sx={{ fontWeight: "bold", mb: 0.75 }}>
              4. Vocal Reactions (Chatterbox Turbo)
            </Typography>
            <Typography variant="body2" sx={{ mb: 1 }}>
              Place these tags inline where you want a non-speech vocal sound. In Standard/Kokoro mode they are cleanly filtered out without altering your script, and automatically become active again when you switch back to Turbo:
            </Typography>
            <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.75 }}>
              {TURBO_REACTION_TAGS.map((tag) => (
                <Chip
                  key={tag}
                  label={`[${tag}]`}
                  size="small"
                  variant="outlined"
                  sx={{ fontFamily: "monospace", fontSize: "0.75rem" }}
                />
              ))}
            </Box>
          </Box>

          {/* 5. Example Script */}
          <Box>
            <Stack direction="row" sx={{ alignItems: "center", justifyContent: "space-between", mb: 0.75 }}>
              <Typography variant="subtitle2" sx={{ fontWeight: "bold" }}>
                5. Multi-Emotion Example Script
              </Typography>
              <Stack direction="row" spacing={1}>
                <Button size="small" startIcon={<CopyIcon fontSize="small" />} onClick={handleCopy}>
                  {copied ? "Copied" : "Copy"}
                </Button>
                {onInsertExample && (
                  <Button
                    size="small"
                    variant="contained"
                    startIcon={<InsertIcon fontSize="small" />}
                    onClick={() => {
                      onInsertExample(EXAMPLE_VOICE_SCRIPT);
                      onClose();
                    }}
                    sx={{ backgroundColor: "#9c27b0", "&:hover": { backgroundColor: "#7b1fa2" } }}
                  >
                    Use Example Script
                  </Button>
                )}
              </Stack>
            </Stack>
            <Paper
              variant="outlined"
              sx={{ p: 1.5, borderRadius: 2, bgcolor: "rgba(0,0,0,0.25)", fontFamily: "monospace", fontSize: "0.8rem", whiteSpace: "pre-wrap" }}
            >
              {EXAMPLE_VOICE_SCRIPT}
            </Paper>
          </Box>

          {/* 6. Long Voiceover & Cloning Tips */}
          <Box>
            <Typography variant="subtitle2" sx={{ fontWeight: "bold", mb: 0.5 }}>
              6. Voice Cloning &amp; Long Voiceover Tips
            </Typography>
            <Typography variant="body2" sx={{ color: "text.secondary" }}>
              • Use a clean 10–20 s reference clip without background music or reverb (Turbo strictly requires &gt; 5 s).{"\n"}
              • Long scripts automatically split near 220 spoken characters on sentence boundaries so quality never drifts.{"\n"}
              • Once you hear a great take, copy its <b>Seed</b> from Studio Monitor to reproduce that exact voice performance while tweaking pauses or lines.
            </Typography>
          </Box>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>Close</Button>
      </DialogActions>
    </Dialog>
  );
};

VoiceMarkupLegendDialog.propTypes = {
  open: PropTypes.bool.isRequired,
  onClose: PropTypes.func.isRequired,
  onInsertExample: PropTypes.func,
};

export default VoiceMarkupLegendDialog;
