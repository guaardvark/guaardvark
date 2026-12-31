// Reusable context menu component for entity pages (Clients, Websites, Projects, Tasks)
// Uses MUI Menu with anchorPosition pattern matching DocumentsContextMenu styling

import React, { useState } from 'react';
import { Menu, MenuItem, Divider, ListItemIcon, ListItemText, Typography } from '@mui/material';
import CheckIcon from '@mui/icons-material/Check';
import ChevronLeftIcon from '@mui/icons-material/ChevronLeft';
import ChevronRightIcon from '@mui/icons-material/ChevronRight';

const menuStyles = {
  '& .MuiPaper-root': {
    minWidth: 180,
    boxShadow: '0 2px 8px rgba(0,0,0,0.15)',
    borderRadius: '6px',
    border: '1px solid rgba(0,0,0,0.08)',
  },
  '& .MuiMenuItem-root': {
    fontSize: '0.8125rem',
    py: 0.6,
    px: 1.5,
    minHeight: 'auto',
  },
  '& .MuiDivider-root': {
    my: 0.5,
  },
};

/**
 * EntityContextMenu - A generic right-click context menu for entity list pages.
 *
 * @param {object|null} anchorPosition - { top, left } coordinates or null to hide
 * @param {function} onClose - called when the menu should close
 * @param {Array} actions - array of action objects:
 *   { label, onClick, icon?, dividerBefore?, disabled?, color?, checked? }
 *   `checked` (true/false) marks one choice of a set, e.g. a tier; it draws a
 *   tick in the icon column. An action with `children` (actions of the same
 *   shape) opens them in place of the menu's items, under a way back. `hint`
 *   is shown at the right of the item, e.g. its keyboard shortcut. Falsy entries are skipped, so callers can write
 *   `cond && {...}` inline.
 *
 * @param {number} [zIndex] - for a menu opened from something drawn above MUI's
 *   own layers, such as the progress footer
 *
 * Pair it with hooks/useContextMenu, which supplies anchorPosition and onClose.
 * A right-click inside the open menu closes it; React would otherwise bubble
 * that event through the portal to the owner's onContextMenu and reopen it.
 */
const EntityContextMenu = ({ anchorPosition, onClose, actions = [], zIndex }) => {
  const open = Boolean(anchorPosition);
  // The submenu shown, kept with the position it was opened at so a menu
  // opened again elsewhere starts at its top level.
  const [sub, setSub] = useState(null);
  const subAction = sub && sub.at === anchorPosition ? actions.filter(Boolean)[sub.index] : null;
  const shown = subAction?.children
    ? [{ label: subAction.label, icon: <ChevronLeftIcon fontSize="small" />, back: true }, ...subAction.children.filter(Boolean).map((a, i) => (i === 0 ? { ...a, dividerBefore: true } : a))]
    : actions.filter(Boolean);

  if (!open || shown.length === 0) return null;

  // One item with an icon or tick gives every item the icon column, so labels line up.
  const hasIconColumn = shown.some((a) => a.icon || typeof a.checked === 'boolean');

  return (
    <Menu
      open={open}
      onClose={onClose}
      onContextMenu={(e) => {
        e.preventDefault();
        e.stopPropagation();
        onClose();
      }}
      anchorReference="anchorPosition"
      anchorPosition={anchorPosition || { top: 0, left: 0 }}
      sx={zIndex ? { ...menuStyles, zIndex } : menuStyles}
    >
      {shown.map((action, index) => {
        const items = [];

        if (action.dividerBefore) {
          items.push(<Divider key={`divider-${index}`} />);
        }

        items.push(
          <MenuItem
            key={`${index}-${action.label}`}
            onClick={() => {
              if (action.back) return setSub(null);
              if (action.children) return setSub({ index, at: anchorPosition });
              action.onClick?.();
              setSub(null);
              onClose();
            }}
            disabled={action.disabled}
            selected={action.checked === true}
            sx={action.color ? { color: action.color } : undefined}
          >
            {hasIconColumn && (
              <ListItemIcon sx={action.color ? { color: action.color, minWidth: 32 } : { minWidth: 32 }}>
                {typeof action.checked === 'boolean'
                  ? action.checked && <CheckIcon fontSize="small" />
                  : action.icon}
              </ListItemIcon>
            )}
            {hasIconColumn ? (
              <ListItemText slotProps={{
                primary: { sx: { fontSize: '0.8125rem' } }
              }}>
                {action.label}
              </ListItemText>
            ) : (
              action.label
            )}
            {action.hint && (
              <Typography component="span" variant="caption" sx={{ ml: 'auto', pl: 2, opacity: 0.55 }}>
                {action.hint}
              </Typography>
            )}
            {action.children && <ChevronRightIcon fontSize="small" sx={{ ml: 'auto', pl: 1, opacity: 0.7 }} />}
          </MenuItem>
        );

        return items;
      })}
    </Menu>
  );
};

export default EntityContextMenu;
