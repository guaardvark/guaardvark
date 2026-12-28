/**
 * ContextUsedChips - under a reply: what it looked up with search_context and
 * read_context (earlier chats, things the person made, memories, rules), and
 * the passages it was given from the person's documents. An output opens its
 * file; a document opens its passages with their scores; the others name their
 * kind, title and date.
 */
import React, { useState } from "react";
import PropTypes from "prop-types";
import { Box, Chip, Collapse, Tooltip, Typography } from "@mui/material";
import { useUiTranslation } from "../../i18n";
import { guardedMediaSrc } from "../../utils/assetGuard";

const KIND_KEYS = {
  chat: "chat.contextUsed.kinds.chat",
  session: "chat.contextUsed.kinds.chat",
  output: "chat.contextUsed.kinds.output",
  memory: "chat.contextUsed.kinds.memory",
  rule: "chat.contextUsed.kinds.rule",
  doc: "chat.contextUsed.kinds.doc",
  project: "chat.contextUsed.kinds.project",
  client: "chat.contextUsed.kinds.client",
};

const rowSx = { mt: 1, display: "flex", flexWrap: "wrap", gap: 0.5, alignItems: "center" };
const chipSx = { fontSize: "0.7rem", height: 20, maxWidth: 320 };

const legsKey = (legs) => {
  const meaning = legs.includes("vector");
  const keyword = legs.includes("bm25");
  if (meaning && keyword) return "chat.contextUsed.passages.legs.both";
  if (meaning) return "chat.contextUsed.passages.legs.meaning";
  return keyword ? "chat.contextUsed.passages.legs.keyword" : null;
};

const PassagesUsed = ({ items, legs }) => {
  const { t } = useUiTranslation();
  const [open, setOpen] = useState(null);
  const bySource = new Map();
  items.forEach((item) => bySource.set(item.source, [...(bySource.get(item.source) || []), item]));
  const found = legsKey(legs);
  return (
    <Box data-testid="passages-used">
      <Box sx={rowSx}>
        <Typography variant="caption" sx={{ color: "text.secondary", mr: 0.5 }}>
          {t("chat.contextUsed.passages.label")}
        </Typography>
        {[...bySource].map(([name, passages]) => {
          const isOpen = open === name;
          return (
            <Tooltip key={name} placement="top" title={t(isOpen ? "chat.contextUsed.passages.hide" : "chat.contextUsed.passages.show", { name })}>
              <Chip size="small" variant={isOpen ? "filled" : "outlined"} aria-expanded={isOpen}
                label={t("chat.contextUsed.passages.chip", { name, count: passages.length })}
                onClick={() => setOpen(isOpen ? null : name)} sx={chipSx} />
            </Tooltip>
          );
        })}
      </Box>
      <Collapse in={open !== null} unmountOnExit>
        <Box sx={{ mt: 0.75, pl: 1.25, borderLeft: 2, borderColor: "divider", maxHeight: 320, overflowY: "auto" }}>
          {(bySource.get(open) || []).map((item, i) => {
            const facts = [
              item.section,
              item.page && t("chat.contextUsed.passages.page", { page: item.page }),
              item.score != null && t("chat.contextUsed.passages.relevance", { score: item.score.toFixed(2) }),
              item.similarity != null && t("chat.contextUsed.passages.similarity", { score: item.similarity.toFixed(2) }),
            ].filter(Boolean);
            return (
              <Box key={i} sx={{ mb: 1.25 }}>
                {facts.length > 0 && (
                  <Typography variant="caption" sx={{ color: "text.secondary", display: "block" }}>
                    {facts.join(" · ")}
                  </Typography>
                )}
                <Typography variant="body2" sx={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
                  {item.text}
                </Typography>
              </Box>
            );
          })}
          {found && (
            <Typography variant="caption" sx={{ color: "text.secondary" }}>{t(found)}</Typography>
          )}
        </Box>
      </Collapse>
    </Box>
  );
};

PassagesUsed.propTypes = {
  items: PropTypes.arrayOf(PropTypes.shape({
    source: PropTypes.string.isRequired,
    text: PropTypes.string.isRequired,
    page: PropTypes.string,
    section: PropTypes.string,
    score: PropTypes.number,
    similarity: PropTypes.number,
  })).isRequired,
  legs: PropTypes.arrayOf(PropTypes.string).isRequired,
};

const ContextUsedChips = ({ items, passages }) => {
  const { t } = useUiTranslation();
  const used = Array.isArray(items) ? items : [];
  const read = Array.isArray(passages?.items) ? passages.items : [];
  return (
    <>
      {read.length > 0 && <PassagesUsed items={read} legs={passages.legs || []} />}
      {used.length > 0 && (
        <Box data-testid="context-used" sx={rowSx}>
          <Typography variant="caption" sx={{ color: "text.secondary", mr: 0.5 }}>
            {t("chat.contextUsed.label")}
          </Typography>
          {used.map((item) => {
            const kind = t(KIND_KEYS[item.kind] || "chat.contextUsed.kinds.other");
            const title = (item.title || item.ref || "").slice(0, 40);
            const label = item.date ? `${kind} · ${title} · ${item.date}` : `${kind} · ${title}`;
            const open = item.url ? () => window.open(guardedMediaSrc(item.url), "_blank", "noopener") : undefined;
            return (
              <Tooltip key={item.ref} title={item.ref}>
                <Chip size="small" variant="outlined" label={label} onClick={open} sx={chipSx} />
              </Tooltip>
            );
          })}
        </Box>
      )}
    </>
  );
};

ContextUsedChips.propTypes = {
  items: PropTypes.arrayOf(PropTypes.shape({
    ref: PropTypes.string.isRequired,
    kind: PropTypes.string,
    title: PropTypes.string,
    date: PropTypes.string,
    url: PropTypes.string,
  })),
  passages: PropTypes.shape({ items: PropTypes.array, legs: PropTypes.array }),
};

export default ContextUsedChips;
