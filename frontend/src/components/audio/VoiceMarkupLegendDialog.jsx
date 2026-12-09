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
  VOICE_EMOTION_ALIASES,
  VOICE_EMOTION_ORDER,
  VOICE_EMOTION_PRESETS,
} from "../../utils/voiceMarkup";
import { useUiTranslation } from "../../i18n";

const Code = ({ children }) => (
  <Box component="code" sx={{ fontFamily: "monospace", fontSize: "0.8rem", whiteSpace: "nowrap" }}>{children}</Box>
);
Code.propTypes = { children: PropTypes.node };

const Section = ({ title, children }) => (
  <Box>
    <Typography variant="subtitle2" sx={{ fontWeight: "bold", mb: 0.75 }}>{title}</Typography>
    {children}
  </Box>
);
Section.propTypes = { title: PropTypes.string, children: PropTypes.node };

// A tag beside what it does, one per line.
const TagLine = ({ tag, children }) => (
  <Typography variant="body2">
    <Code>{tag}</Code> {children}
  </Typography>
);
TagLine.propTypes = { tag: PropTypes.string, children: PropTypes.node };

// The Voice tab's Markup guide: every tag the voice backends read
// (plugins/audio_foundry/backends/voice_markup.py), which model uses which,
// and an example script. docs/VOICE_MARKUP_GUIDE.md is the same guide on paper.
const VoiceMarkupLegendDialog = ({ open, onClose, onInsertExample }) => {
  const { t } = useUiTranslation();
  const [copied, setCopied] = useState(false);
  const m = (key, opts) => t(`audio.voiceMarkup.${key}`, opts);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(EXAMPLE_VOICE_SCRIPT);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // The clipboard is refused on a page served over plain http from another machine.
    }
  };

  const used = m("used");
  const leftOut = m("leftOut");

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth scroll="paper">
      <DialogTitle sx={{ fontWeight: "bold" }}>{m("guideTitle")}</DialogTitle>
      <DialogContent dividers>
        <Stack spacing={3}>
          <Typography variant="body2" sx={{ color: "text.secondary" }}>{m("guideIntro")}</Typography>

          <Section title={m("pausesTitle")}>
            <Stack spacing={0.5}>
              <TagLine tag="[pause 1.5s]">{m("pauseTag")}</TagLine>
              <Typography variant="body2">{m("blankLine")}</Typography>
              <Typography variant="body2" sx={{ color: "text.secondary" }}>{m("punctuation")}</Typography>
            </Stack>
          </Section>

          <Section title={m("emotionsTitle")}>
            <Typography variant="body2" sx={{ mb: 1 }}>
              <Code>[angry]…[/angry]</Code> {m("emotionsIntro")}
            </Typography>
            <Table size="small">
              <TableHead>
                <TableRow>
                  <TableCell>{m("colTag")}</TableCell>
                  <TableCell>{m("colAlso")}</TableCell>
                  <TableCell>{m("colValues")}</TableCell>
                  <TableCell>{m("colFeel")}</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {VOICE_EMOTION_ORDER.map((key) => {
                  const p = VOICE_EMOTION_PRESETS[key];
                  return (
                    <TableRow key={key}>
                      <TableCell><Code>[{key}]</Code></TableCell>
                      <TableCell>{(VOICE_EMOTION_ALIASES[key] || []).map((a) => `[${a}]`).join(" ") || "—"}</TableCell>
                      <TableCell sx={{ fontFamily: "monospace", fontSize: "0.75rem" }}>
                        {p.exaggeration.toFixed(2)} / {p.cfg_weight.toFixed(2)} / {p.temperature.toFixed(2)}
                      </TableCell>
                      <TableCell>{m(`feel.${key}`)}</TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </Section>

          <Section title={m("fineTitle")}>
            <Stack spacing={0.5}>
              <TagLine tag="[intensity 1.3]…[/intensity]">{m("intensityTag")}</TagLine>
              <TagLine tag="[pace 0.3]…[/pace]">{m("paceTag")}</TagLine>
              <TagLine tag="[temperature 0.6]…[/temperature]">{m("temperatureTag")}</TagLine>
              <TagLine tag={"\\[pause 2s]"}>{m("escapeTag")}</TagLine>
            </Stack>
          </Section>

          <Section title={m("reactionsTitle")}>
            <Typography variant="body2" sx={{ mb: 1 }}>{m("reactionsIntro")}</Typography>
            <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.75 }}>
              {TURBO_REACTION_TAGS.map((tag) => (
                <Chip key={tag} label={`[${tag}]`} size="small" variant="outlined" sx={{ fontFamily: "monospace", fontSize: "0.75rem" }} />
              ))}
            </Box>
          </Section>

          <Section title={m("enginesTitle")}>
            <Table size="small">
              <TableHead>
                <TableRow>
                  <TableCell>{m("colFeature")}</TableCell>
                  <TableCell>{m("colStandard")}</TableCell>
                  <TableCell>{m("colTurbo")}</TableCell>
                  <TableCell>{m("colKokoro")}</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                <TableRow>
                  <TableCell>{m("rowPauses")}</TableCell>
                  <TableCell>{used}</TableCell>
                  <TableCell>{used}</TableCell>
                  <TableCell>{used}</TableCell>
                </TableRow>
                <TableRow>
                  <TableCell>{m("rowEmotions")}</TableCell>
                  <TableCell>{used}</TableCell>
                  <TableCell>{leftOut}</TableCell>
                  <TableCell>{leftOut}</TableCell>
                </TableRow>
                <TableRow>
                  <TableCell>{m("rowReactions")}</TableCell>
                  <TableCell>{leftOut}</TableCell>
                  <TableCell>{used}</TableCell>
                  <TableCell>{leftOut}</TableCell>
                </TableRow>
              </TableBody>
            </Table>
          </Section>

          <Box>
            <Stack direction="row" sx={{ alignItems: "center", justifyContent: "space-between", mb: 0.75 }}>
              <Typography variant="subtitle2" sx={{ fontWeight: "bold" }}>{m("exampleTitle")}</Typography>
              <Stack direction="row" spacing={1}>
                <Button size="small" startIcon={<CopyIcon fontSize="small" />} onClick={handleCopy}>
                  {copied ? m("copied") : m("copy")}
                </Button>
                {onInsertExample && (
                  <Button
                    size="small"
                    variant="contained"
                    startIcon={<InsertIcon fontSize="small" />}
                    onClick={() => { onInsertExample(EXAMPLE_VOICE_SCRIPT); onClose(); }}
                    sx={{ backgroundColor: "#9c27b0", "&:hover": { backgroundColor: "#7b1fa2" } }}
                  >
                    {m("useExample")}
                  </Button>
                )}
              </Stack>
            </Stack>
            <Paper variant="outlined" sx={{ p: 1.5, borderRadius: 2, fontFamily: "monospace", fontSize: "0.8rem", whiteSpace: "pre-wrap" }}>
              {EXAMPLE_VOICE_SCRIPT}
            </Paper>
          </Box>

          <Section title={m("tipsTitle")}>
            <Stack component="ul" spacing={0.5} sx={{ m: 0, pl: 2.5 }}>
              <Typography component="li" variant="body2">{m("tipClip")}</Typography>
              <Typography component="li" variant="body2">{m("tipChunks")}</Typography>
              <Typography component="li" variant="body2">{m("tipSeed")}</Typography>
            </Stack>
          </Section>
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose}>{m("close")}</Button>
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
