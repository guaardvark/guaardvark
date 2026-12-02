// frontend/src/components/share/ShareExportButton.jsx
import React, { useState } from "react";
import { Button } from "@mui/material";
import VerticalIcon from "@mui/icons-material/StayCurrentPortrait";
import ShareExportDialog from "./ShareExportDialog";
import { useUiTranslation } from "../../i18n";

/**
 * A button that opens the vertical / square export dialog for one finished
 * video, for pages that only need to offer it next to their Download.
 *
 * @param {{documentId?: number, batchId?: string, video?: string}} source
 * @param {boolean} [short] the short label, for tight toolbars
 * Other props go to the Button.
 */
const ShareExportButton = ({ source, short = false, ...buttonProps }) => {
  const { t } = useUiTranslation();
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        size="small"
        startIcon={<VerticalIcon />}
        sx={{ textTransform: "none" }}
        {...buttonProps}
        onClick={() => setOpen(true)}
      >
        {short ? t("share.export.openShort") : t("share.export.open")}
      </Button>
      <ShareExportDialog open={open} source={open ? source : null} onClose={() => setOpen(false)} />
    </>
  );
};

export default ShareExportButton;
