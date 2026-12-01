// frontend/src/components/settings/ui/ChangedDot.jsx
// A small mark beside a closed section's heading: something inside is set away
// from its default and still applies. `title` says so in words.

import React from "react";
import PropTypes from "prop-types";
import { Box, Tooltip } from "@mui/material";

const ChangedDot = ({ title }) => (
  <Tooltip title={title} arrow>
    <Box
      component="span"
      role="img"
      aria-label={title}
      sx={{ display: "inline-block", width: 7, height: 7, ml: 0.75, borderRadius: "50%", bgcolor: "primary.main" }}
    />
  </Tooltip>
);

ChangedDot.propTypes = { title: PropTypes.string.isRequired };

export default ChangedDot;
