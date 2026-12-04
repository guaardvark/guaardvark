// The X on a Recent Batches row or card: deletes the batch from disk after a
// one-line confirmation anchored at the X. Hiding a batch from the list is a
// separate action (Hide from list / Hide All from List).

import React, { forwardRef, useImperativeHandle, useRef, useState } from 'react';
import { IconButton, Tooltip } from '@mui/material';
import { Close as CloseIcon } from '@mui/icons-material';
import ConfirmPopover from '../common/ConfirmPopover';
import { useUiTranslation } from '../../i18n';

/**
 * @param {Object} props
 * @param {string} props.batchId
 * @param {string} props.name - shown in the confirmation
 * @param {number} props.imageCount
 * @param {boolean} [props.live] - queued or rendering: the X is disabled
 * @param {(batchId: string) => Promise<unknown>} props.onDelete - rejects with an Error to show
 * Ref: `open()` shows the confirmation, for a context-menu entry.
 */
const BatchDeleteButton = forwardRef(function BatchDeleteButton(
  { batchId, name, imageCount, live = false, onDelete, className, buttonSx, iconSx },
  ref,
) {
  const { t } = useUiTranslation();
  const buttonRef = useRef(null);
  const [anchorEl, setAnchorEl] = useState(null);

  useImperativeHandle(ref, () => ({
    open: () => {
      if (!live && buttonRef.current) setAnchorEl(buttonRef.current);
    },
  }), [live]);

  const message = imageCount > 0
    ? t('images.batchCard.deleteConfirm', { name, count: imageCount })
    : t('images.batchCard.deleteConfirmEmpty', { name });
  const tooltip = live ? t('images.batchCard.deleteLive') : t('images.batchCard.deleteTooltip');

  return (
    <>
      <Tooltip title={tooltip}>
        {/* A disabled button fires no events; the span keeps the tooltip. */}
        <span className={className} style={{ display: 'inline-flex' }}>
          <IconButton
            ref={buttonRef}
            size="small"
            disabled={live}
            aria-label={t('images.batchCard.deleteTooltip')}
            aria-haspopup="dialog"
            onClick={(e) => { e.stopPropagation(); setAnchorEl(e.currentTarget); }}
            onKeyDown={(e) => e.stopPropagation()}
            sx={buttonSx}
          >
            <CloseIcon sx={iconSx || { fontSize: 18 }} />
          </IconButton>
        </span>
      </Tooltip>
      <ConfirmPopover
        anchorEl={anchorEl}
        message={message}
        confirmLabel={t('images.batchCard.deleteConfirmAction')}
        onConfirm={() => onDelete(batchId)}
        onClose={() => setAnchorEl(null)}
      />
    </>
  );
});

export default BatchDeleteButton;
