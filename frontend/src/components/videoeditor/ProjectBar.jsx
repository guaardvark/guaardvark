// The project line of the Cut card: the name the cut is saved under, whether
// it has changed since, and a File menu: New Project, Open…, Save (Ctrl+S),
// Save As…, Rename…. It fetches nothing; useEditorTools owns the project. A
// cut that has no name yet is asked for one when it is saved.
import React, { useEffect, useRef, useState } from "react";
import {
  Box,
  Paper,
  Stack,
  Typography,
  Tooltip,
  Button,
  IconButton,
  Menu,
  MenuItem,
  ListItemIcon,
  ListItemText,
  Divider,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  TextField,
} from "@mui/material";
import {
  InsertDriveFile as FileIcon,
  Add as NewIcon,
  FolderOpen as OpenIcon,
  Save as SaveIcon,
  SaveAs as SaveAsIcon,
  DriveFileRenameOutline as RenameIcon,
} from "@mui/icons-material";
import { useUiTranslation } from "../../i18n";

const ProjectBar = ({
  projectName = null,
  isDirty = false,
  isSaving = false,
  onNew,
  onOpen,
  onSave,
  onSaveAs,
  onRename,
  suggestedName = "",
}) => {
  const { t } = useUiTranslation();
  const [menuAnchor, setMenuAnchor] = useState(null);
  // dialog state: { mode: "saveAs" | "rename" } | null
  const [dialog, setDialog] = useState(null);
  const [draftName, setDraftName] = useState("");

  const menuOpen = Boolean(menuAnchor);

  // Keyboard: Ctrl/Cmd+S → onSave. Mounted-only; cleaned up on unmount.
  const onSaveRef = useRef(onSave);
  const save = () => {
    if (projectName) onSave?.();
    else if (isDirty) openDialog("saveAs");
  };
  onSaveRef.current = save;

  useEffect(() => {
    const handler = (e) => {
      if ((e.ctrlKey || e.metaKey) && (e.key === "s" || e.key === "S")) {
        e.preventDefault();
        onSaveRef.current?.();
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, []);

  const openMenu = (e) => setMenuAnchor(e.currentTarget);
  const closeMenu = () => setMenuAnchor(null);

  const handleNew = () => {
    closeMenu();
    onNew?.();
  };

  const handleOpen = () => {
    closeMenu();
    onOpen?.();
  };

  const handleSave = () => {
    closeMenu();
    save();
  };

  const openDialog = (mode) => {
    closeMenu();
    setDraftName(mode === "rename" ? projectName || "" : projectName ? t("videoEditor.tools.cut.projectCopy", { name: projectName }) : suggestedName);
    setDialog({ mode });
  };

  const closeDialog = () => setDialog(null);

  const submitDialog = () => {
    const name = draftName.trim();
    if (!name) return;
    if (dialog?.mode === "saveAs") onSaveAs?.(name);
    else if (dialog?.mode === "rename") onRename?.(name);
    closeDialog();
  };

  const handleDialogKeyDown = (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      submitDialog();
    }
  };

  const savingCaption = isSaving
    ? t("videoEditor.project.saving")
    : !projectName && !isDirty ? "" : isDirty ? t("videoEditor.project.unsaved") : t("videoEditor.project.saved");

  return (
    <>
      <Paper
        elevation={0}
        sx={{
          display: "flex",
          alignItems: "center",
          gap: 1,
          px: 1,
          py: 0.5,
          borderBottom: 1,
          borderColor: "divider",
          bgcolor: "transparent",
          backgroundImage: "none",
          minHeight: 36,
        }}
        className="non-draggable"
      >
        <Button
          size="small"
          variant="text"
          color="inherit"
          startIcon={<FileIcon fontSize="small" />}
          onClick={openMenu}
          sx={{ textTransform: "none", fontSize: "0.8rem" }}
        >
          {t("videoEditor.project.file")}
        </Button>

        <Box sx={{ flex: 1, minWidth: 0 }}>
          <Stack direction="row" spacing={0.75} sx={{ alignItems: "center", minWidth: 0 }}>
            {isDirty && (
              <Box
                component="span"
                aria-label={t("videoEditor.project.unsavedChanges")}
                sx={{ color: "warning.main", fontSize: "1rem", lineHeight: 1 }}
              >
                •
              </Box>
            )}
            <Typography
              variant="subtitle2"
              noWrap
              title={projectName || undefined}
              sx={{ fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
            >
              {projectName || t("videoEditor.tools.cut.projectUnnamed")}
            </Typography>
          </Stack>
        </Box>

        <Typography variant="caption" sx={{ color: "text.secondary", fontSize: "0.7rem" }}>
          {savingCaption}
        </Typography>
        <Tooltip title={`${t("videoEditor.project.save")} (Ctrl+S)`}>
          <span>
            <IconButton
              size="small"
              aria-label={t("videoEditor.project.save")}
              onClick={save}
              disabled={!isDirty || isSaving}
            >
              <SaveIcon fontSize="small" />
            </IconButton>
          </span>
        </Tooltip>
      </Paper>

      <Menu
        anchorEl={menuAnchor}
        open={menuOpen}
        onClose={closeMenu}
        anchorOrigin={{ vertical: "bottom", horizontal: "left" }}
        transformOrigin={{ vertical: "top", horizontal: "left" }}
      >
        <MenuItem onClick={handleNew}>
          <ListItemIcon>
            <NewIcon fontSize="small" />
          </ListItemIcon>
          <ListItemText>{t("videoEditor.project.new")}</ListItemText>
        </MenuItem>
        <MenuItem onClick={handleOpen}>
          <ListItemIcon>
            <OpenIcon fontSize="small" />
          </ListItemIcon>
          <ListItemText>{t("videoEditor.project.open")}</ListItemText>
        </MenuItem>
        <Divider />
        <MenuItem onClick={handleSave} disabled={!isDirty}>
          <ListItemIcon>
            <SaveIcon fontSize="small" />
          </ListItemIcon>
          <ListItemText>{t("videoEditor.project.save")}</ListItemText>
          <Typography variant="caption" sx={{ color: "text.secondary", ml: 2 }}>
            Ctrl+S
          </Typography>
        </MenuItem>
        <MenuItem onClick={() => openDialog("saveAs")} disabled={!projectName && !isDirty}>
          <ListItemIcon>
            <SaveAsIcon fontSize="small" />
          </ListItemIcon>
          <ListItemText>{t("videoEditor.project.saveAsMenu")}</ListItemText>
        </MenuItem>
        <MenuItem onClick={() => openDialog("rename")} disabled={!projectName}>
          <ListItemIcon>
            <RenameIcon fontSize="small" />
          </ListItemIcon>
          <ListItemText>{t("videoEditor.project.renameMenu")}</ListItemText>
        </MenuItem>
      </Menu>

      <Dialog open={Boolean(dialog)} onClose={closeDialog} maxWidth="xs" fullWidth>
        <DialogTitle sx={{ pb: 1 }}>
          {dialog?.mode === "saveAs" ? t("videoEditor.project.saveAsTitle") : t("videoEditor.project.renameTitle")}
        </DialogTitle>
        <DialogContent>
          <TextField
            autoFocus
            fullWidth
            size="small"
            margin="dense"
            label={t("videoEditor.project.name")}
            value={draftName}
            onChange={(e) => setDraftName(e.target.value)}
            onKeyDown={handleDialogKeyDown}
          />
        </DialogContent>
        <DialogActions>
          <Button onClick={closeDialog} color="inherit">
            {t("videoEditor.project.cancel")}
          </Button>
          <Button onClick={submitDialog} variant="contained" disabled={!draftName.trim()}>
            {dialog?.mode === "saveAs" ? t("videoEditor.project.saveAs") : t("videoEditor.project.rename")}
          </Button>
        </DialogActions>
      </Dialog>
    </>
  );
};

export default ProjectBar;
