// What a VarkVid plan sets for the whole video: the words that stay across the
// top, and how names are spoken. Folded away until one of them is in use.

import React, { useState } from "react";
import PropTypes from "prop-types";
import { Box, Button, Collapse, Stack, TextField, Typography } from "@mui/material";
import ExpandLessIcon from "@mui/icons-material/ExpandLess";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";

const SIDE_CHARS = 40;

/** "Kubota = koo-BOH-tah" per line, as the plan's {name: how it sounds}. */
export const readNames = (text) =>
  Object.fromEntries(
    text.split("\n").flatMap((line) => {
      const at = line.indexOf("=");
      const [name, said] = at < 0 ? ["", ""] : [line.slice(0, at).trim(), line.slice(at + 1).trim()];
      return name && said ? [[name, said]] : [];
    }),
  );
const writeNames = (names) => Object.entries(names || {}).map(([name, said]) => `${name} = ${said}`).join("\n");

const BannerAndNames = ({ banner, sayAs, onBanner, onSayAs, t }) => {
  const pictured = Boolean(banner?.media || banner?.media_tall);
  const used = pictured || Boolean(banner?.left || banner?.right) || Object.keys(sayAs || {}).length > 0;
  const [open, setOpen] = useState(used);
  // Kept as typed: a line without its "=" yet must not vanish.
  const [names, setNames] = useState(() => writeNames(sayAs));
  const side = (name) => (e) => onBanner({ ...banner, [name]: e.target.value });
  return (
    <Box sx={{ flexShrink: 0 }}>
      <Button
        size="small"
        sx={{ textTransform: "none", px: 0.5 }}
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        endIcon={open ? <ExpandLessIcon /> : <ExpandMoreIcon />}
      >
        {t("varkvid.whole.toggle")}
      </Button>
      <Collapse in={open}>
        <Stack spacing={1.25} sx={{ pt: 1 }}>
          {pictured ? (
            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
              <Typography variant="body2" sx={{ flexGrow: 1 }}>{t("varkvid.whole.bannerPicture")}</Typography>
              <Button size="small" sx={{ textTransform: "none" }} onClick={() => onBanner({})}>{t("varkvid.whole.bannerRemove")}</Button>
            </Stack>
          ) : (
            <Stack direction="row" spacing={1.25} useFlexGap sx={{ flexWrap: "wrap" }}>
              {["left", "right"].map((name) => (
                <TextField
                  key={name}
                  size="small"
                  sx={{ flex: "1 1 160px" }}
                  label={t(`varkvid.whole.banner_${name}`)}
                  value={banner?.[name] || ""}
                  onChange={side(name)}
                  slotProps={{ htmlInput: { maxLength: SIDE_CHARS } }}
                />
              ))}
            </Stack>
          )}
          <TextField
            size="small"
            multiline
            minRows={1}
            maxRows={5}
            label={t("varkvid.whole.names")}
            placeholder="Nguyen = win"
            helperText={t("varkvid.whole.namesHelp")}
            value={names}
            onChange={(e) => {
              setNames(e.target.value);
              onSayAs(readNames(e.target.value));
            }}
          />
        </Stack>
      </Collapse>
    </Box>
  );
};

BannerAndNames.propTypes = {
  banner: PropTypes.object,
  sayAs: PropTypes.object,
  onBanner: PropTypes.func.isRequired,
  onSayAs: PropTypes.func.isRequired,
  t: PropTypes.func.isRequired,
};

export default BannerAndNames;
