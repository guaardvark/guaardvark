import React, { createContext, useContext, useState, useCallback } from "react";
import { Snackbar, Alert } from "@mui/material";
import { BrandLogo } from "../branding";
import { useAppStore } from "../../stores/useAppStore";

const SnackbarContext = createContext(null);

const DEFAULT_AUTO_HIDE_MS = 6000;

// Middle of the page, for a message that would otherwise sit on the update
// notice and its Restart button at the bottom. Snackbar only anchors to the
// top or bottom edge, so the top anchor is moved down to the middle.
const CENTERED_SX = {
  top: { xs: "50%", sm: "50%" },
  bottom: "auto",
  transform: { xs: "translateY(-50%)", sm: "translate(-50%, -50%)" },
};

// Above the update notice (UpdateAppliedBanner, 36px up from the bottom), so
// a bottom message never covers its Restart or Reload button.
const ABOVE_UPDATE_NOTICE_SX = { bottom: { xs: 88, sm: 88 } };

// showMessage options for "the update is in, now restart": in the middle of
// the page and up a little longer, so the Restart notice stays reachable.
export const UPDATE_DONE_MESSAGE = Object.freeze({ placement: "center", autoHideMs: 8000 });

export const SnackbarProvider = ({ children }) => {
  const [snackbar, setSnackbar] = useState({
    open: false,
    message: "",
    severity: "info",
    placement: "bottom",
    autoHideMs: DEFAULT_AUTO_HIDE_MS,
  });
  const updateNoticeVisible = useAppStore((s) => s.updateNoticeVisible);

  /**
   * options.placement: "bottom" (default) or "center".
   * options.autoHideMs: how long it stays; the X closes it sooner.
   */
  const showMessage = useCallback((message, severity = "info", options = {}) => {
    setSnackbar({
      open: true,
      message,
      severity,
      placement: options.placement === "center" ? "center" : "bottom",
      autoHideMs: options.autoHideMs || DEFAULT_AUTO_HIDE_MS,
    });
  }, []);

  const handleClose = useCallback((event, reason) => {
    if (reason === "clickaway") return;
    setSnackbar((prev) => ({ ...prev, open: false }));
  }, []);

  return (
    <SnackbarContext.Provider
      value={{ showMessage, closeSnackbar: handleClose }}
    >
      {children}
      <Snackbar
        open={snackbar.open}
        autoHideDuration={snackbar.autoHideMs}
        onClose={handleClose}
        anchorOrigin={{ vertical: snackbar.placement === "center" ? "top" : "bottom", horizontal: "center" }}
        sx={
          snackbar.placement === "center"
            ? CENTERED_SX
            : updateNoticeVisible
              ? ABOVE_UPDATE_NOTICE_SX
              : undefined
        }
      >
        <Alert
          onClose={handleClose}
          severity={snackbar.severity || "info"}
          variant="outlined"
          icon={<BrandLogo size={20} variant={snackbar.severity || "info"} />}
          sx={{
            width: "100%",
            backgroundColor: "rgba(8, 10, 14, 0.85)",
            backdropFilter: "blur(12px)",
            border: "1px solid rgba(138, 155, 174, 0.25)",
            borderRadius: "8px",
            color: "rgba(255, 255, 255, 0.8)",
            fontFamily: '"Lato", sans-serif',
            '& .MuiAlert-icon': {
              color: 'inherit',
            },
            '& .MuiAlert-action': {
              color: 'rgba(255, 255, 255, 0.5)',
            },
          }}
        >
          {snackbar.message}
        </Alert>
      </Snackbar>
    </SnackbarContext.Provider>
  );
};

export const useSnackbar = () => {
  const ctx = useContext(SnackbarContext);
  if (ctx === undefined)
    throw new Error("useSnackbar must be used within a SnackbarProvider");
  return ctx;
};
