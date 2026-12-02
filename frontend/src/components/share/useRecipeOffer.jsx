// frontend/src/components/share/useRecipeOffer.jsx
// For places that take a dropped file for another reason (the chat attaches
// it): when the file carries the settings it was made with, offer to open
// them in the page that made it. The file's own handling is not changed.
//
//   const recipeOffer = useRecipeOffer();
//   onFiles: (files) => { attach(files); recipeOffer.check(files); }
//   ...{recipeOffer.element}

import React, { useCallback, useState } from "react";
import { Alert, Button, Snackbar } from "@mui/material";
import { useNavigate } from "react-router-dom";
import { firstRecipeAmong, recipePage, stashRecipe } from "../../api/embeddedRecipeService";
import { recipeLabel } from "../../utils/embeddedRecipe";
import { useUiTranslation } from "../../i18n";

// Mounted only while an offer shows, so a host rendered outside a router
// (a unit test of the chat card) never needs one.
const OpenRecipeButton = ({ recipe, onOpened }) => {
  const { t } = useUiTranslation();
  const navigate = useNavigate();
  const open = () => {
    stashRecipe(recipe);
    onOpened();
    navigate(recipePage(recipe));
  };
  return (
    <Button color="inherit" size="small" onClick={open} sx={{ textTransform: "none", whiteSpace: "nowrap" }}>
      {recipe.kind === "video" ? t("share.recipe.openInVideo") : t("share.recipe.openInImage")}
    </Button>
  );
};

export default function useRecipeOffer() {
  const { t } = useUiTranslation();
  const [found, setFound] = useState(null);

  const check = useCallback(async (files) => {
    const hit = await firstRecipeAmong(files);
    if (hit) setFound(hit.recipe);
  }, []);

  const close = useCallback((_event, reason) => {
    if (reason !== "clickaway") setFound(null);
  }, []);

  const element = found ? (
    <Snackbar open autoHideDuration={12000} onClose={close} anchorOrigin={{ vertical: "bottom", horizontal: "center" }}>
      <Alert
        severity="info"
        variant="filled"
        action={<OpenRecipeButton recipe={found} onOpened={() => setFound(null)} />}
      >
        {t("share.recipe.carriesSettings", { label: recipeLabel(found) })}
      </Alert>
    </Snackbar>
  ) : null;

  return { check, element };
}
