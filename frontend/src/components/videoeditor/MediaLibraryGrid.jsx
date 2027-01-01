// frontend/src/components/videoeditor/MediaLibraryGrid.jsx
//
// Grid presenter — folders intermixed with items, all sorted by most-
// recent timestamp descending. Exists as a sibling to MediaLibraryList
// so MediaLibraryPanel can swap presenters without touching state.
import React from "react";
import { Grid, Typography } from "@mui/material";
import FolderTile from "./FolderTile";
import MediaTile from "./MediaTile";
import { useUiTranslation } from "../../i18n";
import { mergeTiles } from "./groupByFolder";

const MediaLibraryGrid = ({ grouping, kind, onItemClick, onItemDragStart, onFolderOpen, selectedIds = [] }) => {
  const { t } = useUiTranslation();
  const tiles = mergeTiles(grouping);
  const order = tiles.filter((tile) => tile.kind !== "folder").map((tile) => tile.item.id);

  if (tiles.length === 0) {
    return (
      <Typography variant="caption" sx={{ color: "text.secondary", p: 1, display: "block" }}>
        {t("videoEditor.media.empty")}
      </Typography>
    );
  }

  return (
    <Grid container spacing={1}>
      {tiles.map((tile) =>
        tile.kind === "folder" ? (
          <Grid key={`folder-${tile.group.folder.id}`} size={6}>
            <FolderTile group={tile.group} variant="grid" onOpen={onFolderOpen} />
          </Grid>
        ) : (
          <Grid key={`${kind}-${tile.item.id}`} size={6}>
            <MediaTile
              item={tile.item}
              kind={kind}
              variant="grid"
              selected={selectedIds.includes(tile.item.id)}
              onClick={(item, itemKind, e) => onItemClick?.(item, itemKind, e, order)}
              onDragStart={onItemDragStart}
            />
          </Grid>
        ),
      )}
    </Grid>
  );
};

export default MediaLibraryGrid;
