/**
 * ContextUsedChips - under a reply: what it looked up with search_context and
 * read_context (earlier chats, things the person made, memories, rules). An
 * output opens its file; the others name their kind, title and date.
 */
import React from "react";
import PropTypes from "prop-types";
import { Box, Chip, Tooltip, Typography } from "@mui/material";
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

const ContextUsedChips = ({ items }) => {
  const { t } = useUiTranslation();
  if (!Array.isArray(items) || items.length === 0) return null;
  return (
    <Box data-testid="context-used" sx={{ mt: 1, display: "flex", flexWrap: "wrap", gap: 0.5, alignItems: "center" }}>
      <Typography variant="caption" sx={{ color: "text.secondary", mr: 0.5 }}>
        {t("chat.contextUsed.label")}
      </Typography>
      {items.map((item) => {
        const kind = t(KIND_KEYS[item.kind] || "chat.contextUsed.kinds.other");
        const title = (item.title || item.ref || "").slice(0, 40);
        const label = item.date ? `${kind} · ${title} · ${item.date}` : `${kind} · ${title}`;
        const open = item.url ? () => window.open(guardedMediaSrc(item.url), "_blank", "noopener") : undefined;
        return (
          <Tooltip key={item.ref} title={item.ref}>
            <Chip size="small" variant="outlined" label={label} onClick={open}
              sx={{ fontSize: "0.7rem", height: 20, maxWidth: 320 }} />
          </Tooltip>
        );
      })}
    </Box>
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
};

export default ContextUsedChips;
