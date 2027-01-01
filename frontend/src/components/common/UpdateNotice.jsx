// frontend/src/components/common/UpdateNotice.jsx
// Mounted once in App. The first page load after the installed version went
// up says "Updated to X.Y.Z. See what's new." and opens that version's
// changelog section. Shown only when the backend says this install ran an
// older version before, and once per browser: the version seen is kept in
// localStorage (utils/updateNotice.js). Reads only this install's own backend.
/* eslint-env browser */

import React, { useEffect, useState } from "react";
import { Alert, Button, IconButton, Snackbar } from "@mui/material";
import CloseIcon from "@mui/icons-material/Close";
import { getUpdateStatus, getWhatsNew } from "../../api/updateService";
import { markVersionSeen, versionToAnnounce } from "../../utils/updateNotice";
import WhatsNewDialog from "../settings/WhatsNewDialog";
import { useUiTranslation } from "../../i18n";

const K = "settingsSections.updates.notice";

const UpdateNotice = () => {
  const { t } = useUiTranslation();
  const [version, setVersion] = useState(null);
  const [notes, setNotes] = useState(null);
  const [dialogOpen, setDialogOpen] = useState(false);

  useEffect(() => {
    let alive = true;
    getUpdateStatus().then((result) => {
      const announce = versionToAnnounce(result?.data?.installed_version, result?.data?.updated_from);
      if (alive && announce) setVersion(announce);
    });
    return () => {
      alive = false;
    };
  }, []);

  const dismiss = () => {
    if (version) markVersionSeen(version);
    setVersion(null);
  };

  const open = async () => {
    const announced = version;
    dismiss();
    // The window opens first: right after an update the backend is busy, and
    // the notes can take a while to arrive.
    setNotes({ version: announced, loading: true });
    setDialogOpen(true);
    const result = await getWhatsNew();
    setNotes(result?.data || { version: announced, markdown: "" });
  };

  return (
    <>
      <Snackbar
        open={Boolean(version)}
        anchorOrigin={{ vertical: "bottom", horizontal: "left" }}
        onClose={(_event, reason) => {
          if (reason !== "clickaway") dismiss();
        }}
      >
        <Alert
          severity="success"
          variant="outlined"
          data-testid="update-notice"
          sx={{ bgcolor: "background.paper", alignItems: "center" }}
          action={
            <>
              <Button color="inherit" size="small" onClick={open} data-testid="update-notice-open">
                {t(`${K}.open`)}
              </Button>
              <IconButton size="small" color="inherit" aria-label={t(`${K}.dismiss`)} onClick={dismiss}>
                <CloseIcon fontSize="inherit" />
              </IconButton>
            </>
          }
        >
          {t(`${K}.updated`, { version: version || "" })}
        </Alert>
      </Snackbar>
      <WhatsNewDialog open={dialogOpen} onClose={() => setDialogOpen(false)} notes={notes} installed />
    </>
  );
};

export default UpdateNotice;
