// frontend/src/components/settings/WhatsNewDialog.jsx
// One release's CHANGELOG.md section. The text comes from the backend, which
// read it from the verified release or the installed files; it is rendered as
// markdown with raw HTML left as text and images dropped, so the notes can
// load nothing and run nothing.

import React from "react";
import { Box, CircularProgress, Dialog, DialogActions, DialogContent, DialogTitle, Typography } from "@mui/material";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ActionButton } from "./ui";
import { useUiTranslation } from "../../i18n";

const K = "settingsSections.updates.whatsNew";

const isWebLink = (href) => /^https?:\/\//i.test(String(href || ""));

const COMPONENTS = {
  img: () => null,
  a: ({ href, children }) =>
    isWebLink(href) ? (
      <a href={href} target="_blank" rel="noopener noreferrer">
        {children}
      </a>
    ) : (
      <span>{children}</span>
    ),
};

/**
 * @param {boolean} open
 * @param {function} onClose
 * @param {{version: string, title?: string, markdown: string, truncated?: boolean, loading?: boolean}|null} notes
 *   loading: they are on their way
 * @param {boolean} [installed] the notes are for the version running now
 */
const WhatsNewDialog = ({ open, onClose, notes, installed = false }) => {
  const { t } = useUiTranslation();
  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth data-testid="whats-new-dialog">
      <DialogTitle sx={{ fontSize: "1rem" }}>
        {t(installed ? `${K}.titleInstalled` : `${K}.title`, { version: notes?.version || "" })}
        {notes?.title && (
          <Typography variant="body2" sx={{ color: "text.secondary" }}>
            {notes.title}
          </Typography>
        )}
      </DialogTitle>
      <DialogContent dividers>
        {notes?.loading ? (
          <Box sx={{ display: "flex", justifyContent: "center", py: 3 }}>
            <CircularProgress size={28} aria-label={t("common.loading")} />
          </Box>
        ) : notes?.markdown ? (
          <Box
            sx={{
              fontSize: "0.875rem",
              lineHeight: 1.55,
              "& ul, & ol": { pl: 2.5, my: 0.5 },
              "& li": { mb: 0.75 },
              "& code": { fontSize: "0.8rem" },
              "& pre": { overflowX: "auto" },
            }}
          >
            <ReactMarkdown remarkPlugins={[remarkGfm]} components={COMPONENTS}>
              {notes.markdown}
            </ReactMarkdown>
            {notes.truncated && (
              <Typography variant="caption" sx={{ color: "text.secondary" }}>
                {t(`${K}.truncated`)}
              </Typography>
            )}
          </Box>
        ) : (
          <Typography variant="body2" sx={{ color: "text.secondary" }}>
            {t(`${K}.none`, { version: notes?.version || "" })}
          </Typography>
        )}
      </DialogContent>
      <DialogActions>
        <ActionButton onClick={onClose}>{t(`${K}.close`)}</ActionButton>
      </DialogActions>
    </Dialog>
  );
};

export default WhatsNewDialog;
