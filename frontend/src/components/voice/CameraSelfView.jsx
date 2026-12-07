import React, { useEffect, useRef, useState } from "react";
import { Box, Button, Chip, IconButton, MenuItem, Select, Snackbar, Tooltip, Typography } from "@mui/material";
import { keyframes } from "@mui/system";
import StopIcon from "@mui/icons-material/Stop";
import AddPhotoAlternateIcon from "@mui/icons-material/AddPhotoAlternate";
import { useShallow } from "zustand/react/shallow";
import { useCameraSession, useCameraSessionState } from "../../contexts/CameraSessionContext";
import { attachToChat } from "../../utils/chatAttachTarget";
import { useUiTranslation } from "../../i18n";

const WIDTH = 240;

const pulse = keyframes`
  0% { box-shadow: 0 0 0 0 rgba(255, 255, 255, 0.9); }
  100% { box-shadow: 0 0 0 10px rgba(255, 255, 255, 0); }
`;

/**
 * The mirrored self-view shown whenever the camera is on, on every page: what
 * the assistant can see, a red "Camera on" chip, the camera picker, Stop, and
 * "Use this frame". It pulses each time a frame goes to the model. Drag it by
 * its top bar.
 */
export default function CameraSelfView() {
  const { t } = useUiTranslation();
  const camera = useCameraSession();
  const state = useCameraSessionState(
    useShallow((s) => ({
      active: s.active,
      error: s.error,
      deviceId: s.deviceId,
      devices: s.devices,
      seenSeq: s.seenSeq,
    }))
  );
  const videoRef = useRef(null);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  const [notice, setNotice] = useState(null);
  const drag = useRef(null);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    video.srcObject = state.active ? camera.getStream() : null;
  }, [camera, state.active, state.deviceId]);

  const onPointerDown = (event) => {
    if (event.target.closest("button, [role=combobox]")) return;
    drag.current = { x: event.clientX - offset.x, y: event.clientY - offset.y };
    event.currentTarget.setPointerCapture?.(event.pointerId);
  };
  const onPointerMove = (event) => {
    if (!drag.current) return;
    setOffset({ x: event.clientX - drag.current.x, y: event.clientY - drag.current.y });
  };
  const onPointerUp = () => {
    drag.current = null;
  };

  const takeFrame = async () => {
    const file = await camera.currentFrameFile();
    if (!file) return;
    setNotice(attachToChat([file]) ? t("chat.camera.frameAttached") : t("chat.camera.noComposer"));
  };

  return (
    <>
      {state.active && (
        <Box
          data-testid="camera-self-view"
          sx={{
            position: "fixed",
            // Top right, under the page header: clear of the composer and its send button.
            right: 16 - offset.x,
            top: 164 + offset.y,
            width: WIDTH,
            zIndex: (theme) => theme.zIndex.modal - 1,
            bgcolor: "background.paper",
            borderRadius: 2,
            boxShadow: 6,
            overflow: "hidden",
          }}
        >
          <Box
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            sx={{ display: "flex", alignItems: "center", gap: 0.5, px: 0.75, py: 0.5, cursor: "move" }}
          >
            <Chip
              size="small"
              color="error"
              label={t("chat.camera.on")}
              sx={{ fontWeight: 600, height: 20 }}
            />
            {state.devices.length > 1 && (
              <Select
                size="small"
                variant="standard"
                value={state.deviceId || ""}
                onChange={(e) => camera.start({ deviceId: e.target.value })}
                inputProps={{ "aria-label": t("chat.camera.device") }}
                sx={{ flex: 1, minWidth: 0, fontSize: "0.75rem" }}
              >
                {state.devices.map((d) => (
                  <MenuItem key={d.deviceId} value={d.deviceId} sx={{ fontSize: "0.8rem" }}>
                    {d.label}
                  </MenuItem>
                ))}
              </Select>
            )}
            <Box sx={{ flex: state.devices.length > 1 ? 0 : 1 }} />
            <Tooltip title={t("chat.camera.stop")}>
              <IconButton size="small" onClick={() => camera.stop()} aria-label={t("chat.camera.stop")} data-testid="camera-stop">
                <StopIcon fontSize="small" />
              </IconButton>
            </Tooltip>
          </Box>
          <Box
            key={state.seenSeq}
            sx={{
              position: "relative",
              lineHeight: 0,
              ...(state.seenSeq ? { animation: `${pulse} 0.6s ease-out` } : {}),
            }}
          >
            <video
              ref={videoRef}
              autoPlay
              muted
              playsInline
              style={{ width: "100%", transform: "scaleX(-1)", display: "block" }}
            />
          </Box>
          <Box sx={{ px: 0.75, py: 0.5 }}>
            <Button
              size="small"
              startIcon={<AddPhotoAlternateIcon fontSize="small" />}
              onClick={takeFrame}
              data-testid="camera-use-frame"
              sx={{ textTransform: "none" }}
            >
              {t("chat.camera.useFrame")}
            </Button>
            <Typography variant="caption" color="text.secondary" sx={{ display: "block", lineHeight: 1.3 }}>
              {t("chat.camera.privacyNote")}
            </Typography>
          </Box>
        </Box>
      )}
      <Snackbar
        open={Boolean(state.error || notice)}
        autoHideDuration={6000}
        onClose={() => {
          setNotice(null);
          camera.clearError();
        }}
        message={state.error || notice}
        anchorOrigin={{ vertical: "bottom", horizontal: "right" }}
      />
    </>
  );
}
