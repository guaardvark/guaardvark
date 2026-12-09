/**
 * AboutYouCard - the person's own words about themselves, which every chat starts with while cards are
 * on, and the switch for the chat's cards and its lookup over earlier chats and outputs.
 */
import React, { useEffect, useState } from "react";
import { Box, Button, Paper, Switch, TextField, Typography, FormControlLabel } from "@mui/material";
import { useUiTranslation } from "../../i18n";
import { getContextCards, setContextCards } from "../../api/settingsService";

const AboutYouCard = () => {
  const { t } = useUiTranslation();
  const [state, setState] = useState(null);
  const [text, setText] = useState("");
  const [note, setNote] = useState("");

  useEffect(() => {
    let live = true;
    getContextCards()
      .then((data) => {
        if (!live || !data) return;
        setState(data);
        setText(data.about_you || "");
      })
      .catch(() => {});
    return () => { live = false; };
  }, []);

  const save = async (changes) => {
    try {
      const data = await setContextCards(changes);
      setState(data);
      setNote(t("agents.memoryPage.saved"));
    } catch {
      setNote(t("agents.memoryPage.saveFailed"));
    }
  };

  if (!state) return null;
  const max = state.about_max || 800;
  return (
    <Paper variant="outlined" sx={{ p: 2, mb: 2 }} data-testid="about-you-card">
      <Box sx={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 2, flexWrap: "wrap" }}>
        <Typography variant="subtitle1">{t("agents.memoryPage.aboutTitle")}</Typography>
        <FormControlLabel
          control={<Switch checked={Boolean(state.enabled)} onChange={(e) => save({ enabled: e.target.checked })} />}
          label={t("agents.memoryPage.cardsSwitch")}
        />
      </Box>
      <Typography variant="body2" sx={{ color: "text.secondary", mb: 1 }}>
        {t("agents.memoryPage.cardsHelp")}
      </Typography>
      <TextField
        fullWidth
        multiline
        minRows={3}
        value={text}
        onChange={(e) => { setText(e.target.value.slice(0, max)); setNote(""); }}
        placeholder={t("agents.memoryPage.aboutPlaceholder")}
        helperText={`${t("agents.memoryPage.aboutHelp", { max })} ${text.length}/${max}`}
      />
      <Box sx={{ display: "flex", alignItems: "center", gap: 1, mt: 1 }}>
        <Button variant="contained" size="small" disabled={text === (state.about_you || "")}
          onClick={() => save({ about_you: text })}>
          {t("agents.memoryPage.save")}
        </Button>
        {note && <Typography variant="caption" sx={{ color: "text.secondary" }}>{note}</Typography>}
      </Box>
    </Paper>
  );
};

export default AboutYouCard;
