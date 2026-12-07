// The social accounts, in a dialog. The Outreach page and Settings each mount
// one; the accounts load when it opens.
import React from "react";
import { Dialog, DialogContent, DialogTitle, IconButton } from "@mui/material";
import CloseIcon from "@mui/icons-material/Close";
import SocialAccountsPanel from "./SocialAccountsPanel";
import { useUiTranslation } from "../../i18n";

const SocialAccountsDialog = ({ open, onClose }) => {
  const { t } = useUiTranslation();
  return (
    <Dialog open={open} onClose={onClose} maxWidth="lg" fullWidth scroll="paper">
      <DialogTitle sx={{ display: "flex", alignItems: "center" }}>
        {t("social.accounts.title")}
        <IconButton onClick={onClose} size="small" aria-label={t("common.close")} sx={{ ml: "auto" }}>
          <CloseIcon fontSize="small" />
        </IconButton>
      </DialogTitle>
      <DialogContent dividers>{open && <SocialAccountsPanel onNavigate={onClose} />}</DialogContent>
    </Dialog>
  );
};

export default SocialAccountsDialog;
