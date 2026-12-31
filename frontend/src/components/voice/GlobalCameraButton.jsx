import React from "react";
import PropTypes from "prop-types";
import { CircularProgress, IconButton, Tooltip } from "@mui/material";
import { useTheme } from "@mui/material/styles";
import VideocamIcon from "@mui/icons-material/Videocam";
import VideocamOutlinedIcon from "@mui/icons-material/VideocamOutlined";
import { useShallow } from "zustand/react/shallow";
import { useCameraSession, useCameraSessionState } from "../../contexts/CameraSessionContext";
import { hasStudio } from "../../config/profile";
import { useUiTranslation } from "../../i18n";
import { useAppStore } from "../../stores/useAppStore";

const SIZES = {
  inline: { box: 40, icon: 22 },
  compact: { box: 24, icon: 15 },
};

/**
 * Turns the camera for video chat on and off. While it is on, each chat turn
 * carries one frame from the moment the question was asked, and the
 * self-view shows what the assistant can see.
 */
const GlobalCameraButton = ({ variant = "inline" }) => {
  const { t } = useUiTranslation();
  const theme = useTheme();
  const camera = useCameraSession();
  const { active, starting } = useCameraSessionState(
    useShallow((s) => ({ active: s.active, starting: s.starting }))
  );
  const installed = useAppStore((state) => hasStudio(state.profile));
  if (!installed) return null;

  const size = SIZES[variant] || SIZES.inline;
  const title = active ? t("chat.camera.stop") : t("chat.camera.start");

  return (
    <Tooltip title={title}>
      <span>
        <IconButton
          aria-label={title}
          aria-pressed={active}
          data-testid="camera-button"
          disabled={starting}
          onClick={() => (active ? camera.stop() : camera.start())}
          sx={{
            width: size.box,
            height: size.box,
            color: active ? theme.palette.error.main : theme.palette.text.secondary,
          }}
        >
          {starting ? (
            <CircularProgress size={size.icon - 4} />
          ) : active ? (
            <VideocamIcon sx={{ fontSize: size.icon }} />
          ) : (
            <VideocamOutlinedIcon sx={{ fontSize: size.icon }} />
          )}
        </IconButton>
      </span>
    </Tooltip>
  );
};

GlobalCameraButton.propTypes = {
  variant: PropTypes.oneOf(["inline", "compact"]),
};

export default GlobalCameraButton;
