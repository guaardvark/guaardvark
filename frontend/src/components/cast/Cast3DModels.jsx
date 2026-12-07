// frontend/src/components/cast/Cast3DModels.jsx
// The 3D models made from one Cast member's samples (their sidecars carry the
// member's id), as a row of previews that open the Studio's 3D tab.

import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Box, Card, CardActionArea, CardMedia, Typography } from "@mui/material";
import { listModels } from "../../api/imageTo3dService";
import { useUiTranslation } from "../../i18n";

const Cast3DModels = ({ subjectId }) => {
  const { t } = useUiTranslation();
  const navigate = useNavigate();
  const [models, setModels] = useState([]);

  useEffect(() => {
    let live = true;
    listModels(subjectId)
      .then((res) => live && setModels(res.data?.models || []))
      .catch(() => live && setModels([]));
    return () => {
      live = false;
    };
  }, [subjectId]);

  if (!models.length) return null;
  return (
    <Box sx={{ mt: 2 }}>
      <Typography variant="subtitle2" sx={{ mb: 1 }}>{t("imageTo3d.castModels")}</Typography>
      <Box sx={{ display: "flex", gap: 1, overflowX: "auto" }}>
        {models.map((row) => (
          <Card key={row.stem} variant="outlined" sx={{ width: 120, flexShrink: 0 }}>
            <CardActionArea onClick={() => navigate("/image-to-3d")}>
              <CardMedia component="img" image={row.urls?.preview_png || row.urls?.clay_png} alt={row.stem} sx={{ aspectRatio: "1", objectFit: "cover" }} />
            </CardActionArea>
          </Card>
        ))}
      </Box>
    </Box>
  );
};

export default Cast3DModels;
