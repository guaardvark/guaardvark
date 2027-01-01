// Play for a voice or a line of narration; Stop while it is loading or playing.

import React from "react";
import PropTypes from "prop-types";
import { CircularProgress, IconButton, Tooltip } from "@mui/material";
import { PlayArrow as PlayIcon, Stop as StopIcon } from "@mui/icons-material";
import { useUiTranslation } from "../../i18n";

const ListenButton = ({ label, state = "", onClick, disabled = false, size = 18, tabIndex, sx }) => {
  const { t } = useUiTranslation();
  const title = state === "loading" ? t("varkvid.hear.loading") : state === "playing" ? t("varkvid.hear.stop") : label;
  return (
    <Tooltip title={title}>
      <span>
        <IconButton
          size="small"
          aria-label={title}
          disabled={disabled}
          tabIndex={tabIndex}
          onClick={onClick}
          sx={{ p: 0.25, color: state ? "primary.main" : "text.secondary", ...sx }}
        >
          {state === "loading"
            ? <CircularProgress size={size} color="inherit" />
            : state === "playing" ? <StopIcon sx={{ fontSize: size }} /> : <PlayIcon sx={{ fontSize: size }} />}
        </IconButton>
      </span>
    </Tooltip>
  );
};

ListenButton.propTypes = {
  label: PropTypes.string.isRequired,
  state: PropTypes.oneOf(["", "loading", "playing"]),
  onClick: PropTypes.func.isRequired,
  disabled: PropTypes.bool,
  size: PropTypes.number,
  tabIndex: PropTypes.number,
  sx: PropTypes.object,
};

export default ListenButton;
