// frontend/src/components/images/ImageLightbox.jsx
// Full-screen image lightbox with keyboard navigation and edit mode.

import React, { useState, useEffect, useCallback, useRef } from 'react';
import { Box, IconButton, Typography, Tooltip as MuiTooltip } from '@mui/material';
import {
  Close as CloseIcon,
  ArrowBack as PrevIcon,
  ArrowForward as NextIcon,
  Download as DownloadIcon,
  Edit as EditIcon,
  IosShare as ShareIcon,
  Casino as SeedIcon,
  AutoFixHigh as AiEditIcon,
  ContentCopy as CopyIcon,
  Check as CheckIcon,
} from '@mui/icons-material';
import { useInRouterContext, useLocation, useNavigate } from 'react-router-dom';
import ImageEditor from './ImageEditor';
import { guardedMediaSrc, isLocalAssetUrl } from '../../utils/assetGuard';
import copyText from '../../utils/copyText';
import { pageOffered } from '../../config/profile';
import { useAppStore } from '../../stores/useAppStore';
import { useUiTranslation } from '../../i18n';

const IMAGE_EDIT_PATH = '/image-edit';

// The lightbox covers the page at z-index 9999, above MUI's tooltip layer
// (1500), so a plain Tooltip opens behind it. Its own tooltips go above.
const LIGHTBOX_Z = 9999;
const Tooltip = (props) => (
  <MuiTooltip {...props} slotProps={{ popper: { sx: { zIndex: LIGHTBOX_Z + 1 } } }} />
);

/** Copies a prompt or a seed so it can be pasted into a new job; a tick says it worked. */
const CopyPromptButton = ({ text, label, copiedLabel }) => {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return undefined;
    const timer = setTimeout(() => setCopied(false), 1500);
    return () => clearTimeout(timer);
  }, [copied]);
  return (
    <Tooltip title={copied ? copiedLabel : label}>
      <IconButton
        size="small"
        aria-label={label}
        onClick={async () => setCopied(await copyText(text))}
        sx={{ color: 'white', opacity: 0.8, p: 0.25, ml: 0.5, flexShrink: 0 }}
      >
        {copied ? <CheckIcon sx={{ fontSize: 16 }} /> : <CopyIcon sx={{ fontSize: 16 }} />}
      </IconButton>
    </Tooltip>
  );
};

/** Opens the picture on the Image Edit page, which copies it in as its photo. */
const AiEditButton = ({ imageUrl, onClose, label }) => {
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const offered = useAppStore((state) => pageOffered(state.profile, IMAGE_EDIT_PATH));
  // The Image Edit page has its own "Edit this result".
  if (!offered || pathname === IMAGE_EDIT_PATH) return null;
  return (
    <Tooltip title={label}>
      <IconButton
        onClick={() => {
          onClose?.();
          navigate(`${IMAGE_EDIT_PATH}?image=${encodeURIComponent(imageUrl)}`);
        }}
        sx={{ color: 'white' }}
        size="small"
        aria-label={label}
      >
        <AiEditIcon />
      </IconButton>
    </Tooltip>
  );
};

const ImageLightbox = ({
  imageUrl,
  imageName = '',
  // Small line under the name, e.g. the prompt a rewrite sent to the model.
  caption = '',
  // The prompt the image was made from, and the one a rewrite sent to the
  // model; each one given gets a Copy button.
  prompt = '',
  sentPrompt = '',
  documentId,
  onClose,
  onPrev,
  onNext,
  onDownload,
  onPublish,
  onImageEdited,
  // The seed this image rendered with; with onUseSeed the toolbar offers to reuse it.
  seed = null,
  // One line of what drew it: model, size, steps, guidance, seed, render time.
  // With a seed, it has a Copy button for it.
  details = '',
  onUseSeed,
  hasPrev = false,
  hasNext = false,
  initialEditMode = false,
}) => {
  const { t } = useUiTranslation();
  const inRouter = useInRouterContext();
  const [editMode, setEditMode] = useState(initialEditMode);

  const handleKeyDown = useCallback((e) => {
    if (editMode) return; // Editor handles its own keys
    if (e.key === 'Escape') onClose?.();
    else if (e.key === 'ArrowLeft' && hasPrev) onPrev?.();
    else if (e.key === 'ArrowRight' && hasNext) onNext?.();
    else if (e.key === 'e') setEditMode(true);
    else if (e.key === 's') onPublish?.();
  }, [onClose, onPrev, onNext, onPublish, hasPrev, hasNext, editMode]);

  useEffect(() => {
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [handleKeyDown]);

  // Reset edit mode on image change (skip initial mount to preserve initialEditMode)
  const prevImageUrlRef = useRef(imageUrl);
  useEffect(() => {
    if (prevImageUrlRef.current !== imageUrl) {
      prevImageUrlRef.current = imageUrl;
      setEditMode(false);
    }
  }, [imageUrl]);

  const handleSaved = useCallback((savedData) => {
    setEditMode(false);
    onImageEdited?.(savedData);
  }, [onImageEdited]);

  if (!imageUrl) return null;

  // Editor overlay
  if (editMode) {
    return (
      <ImageEditor
        imageUrl={imageUrl}
        imageName={imageName}
        documentId={documentId}
        onClose={() => setEditMode(false)}
        onSaved={handleSaved}
      />
    );
  }

  return (
    <Box
      onClick={onClose}
      sx={{
        position: 'fixed',
        top: 0, left: 0, right: 0, bottom: 0,
        backgroundColor: 'rgba(0,0,0,0.92)',
        zIndex: LIGHTBOX_Z,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        cursor: 'pointer',
      }}
    >
      {/* Top bar */}
      <Box
        onClick={(e) => e.stopPropagation()}
        sx={{
          position: 'absolute', top: 0, left: 0, right: 0,
          display: 'flex', alignItems: 'center', justifyContent: 'space-between',
          p: 1, background: 'linear-gradient(rgba(0,0,0,0.7), transparent)',
          zIndex: 1,
        }}
      >
        <Box sx={{ minWidth: 0, flex: 1, mr: 1 }}>
          <Box sx={{ display: 'flex', alignItems: 'center', minWidth: 0 }}>
            <Typography variant="body2" sx={{ color: 'white', ml: 1, opacity: 0.8, minWidth: 0 }} noWrap>
              {imageName}
            </Typography>
            {prompt && (
              <CopyPromptButton text={prompt} label={t('images.details.copyPrompt')} copiedLabel={t('images.lightbox.copied')} />
            )}
          </Box>
          {details && (
            <Box sx={{ display: 'flex', alignItems: 'center', minWidth: 0 }} data-testid="lightbox-render-details">
              <Typography variant="caption" title={details} sx={{ color: 'white', ml: 1, opacity: 0.75, minWidth: 0 }} noWrap>
                {details}
              </Typography>
              {seed != null && (
                <CopyPromptButton text={String(seed)} label={t('images.details.copySeed')} copiedLabel={t('images.lightbox.copied')} />
              )}
            </Box>
          )}
          {caption && (
            <Box sx={{ display: 'flex', alignItems: 'center', minWidth: 0 }}>
              <Typography
                variant="caption"
                title={caption}
                sx={{
                  color: 'white', ml: 1, opacity: 0.6, display: '-webkit-box',
                  WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden', minWidth: 0,
                }}
              >
                {caption}
              </Typography>
              {sentPrompt && (
                <CopyPromptButton text={sentPrompt} label={t('images.details.copySentPrompt')} copiedLabel={t('images.lightbox.copied')} />
              )}
            </Box>
          )}
        </Box>
        <Box sx={{ flexShrink: 0 }}>
          {documentId && (
            <Tooltip title={t('images.lightbox.edit')}>
              <IconButton onClick={() => setEditMode(true)} sx={{ color: 'white' }} size="small">
                <EditIcon />
              </IconButton>
            </Tooltip>
          )}
          {inRouter && isLocalAssetUrl(imageUrl) && !imageUrl.startsWith('data:') && (
            <AiEditButton imageUrl={imageUrl} onClose={onClose} label={t('images.lightbox.aiEdit')} />
          )}
          {onPublish && (
            <Tooltip title={t('images.lightbox.publish')}>
              <IconButton onClick={onPublish} sx={{ color: 'white' }} size="small">
                <ShareIcon />
              </IconButton>
            </Tooltip>
          )}
          {seed != null && onUseSeed && (
            <Tooltip title={t('images.lightbox.useSeedTooltip', { seed })}>
              <IconButton onClick={() => onUseSeed(seed)} sx={{ color: 'white' }} size="small" aria-label={t('images.lightbox.useSeed', { seed })}>
                <SeedIcon />
              </IconButton>
            </Tooltip>
          )}
          {onDownload && (
            <IconButton onClick={onDownload} sx={{ color: 'white' }} size="small" aria-label={t('images.lightbox.download')}>
              <DownloadIcon />
            </IconButton>
          )}
          <IconButton onClick={onClose} sx={{ color: 'white' }} size="small" aria-label={t('common.close')}>
            <CloseIcon />
          </IconButton>
        </Box>
      </Box>

      {/* Previous arrow */}
      {hasPrev && (
        <IconButton
          aria-label={t('images.lightbox.previous')}
          onClick={(e) => { e.stopPropagation(); onPrev?.(); }}
          sx={{
            position: 'absolute', left: 16, color: 'white',
            backgroundColor: 'rgba(0,0,0,0.5)',
            '&:hover': { backgroundColor: 'rgba(0,0,0,0.7)' },
            zIndex: 1,
          }}
        >
          <PrevIcon fontSize="large" />
        </IconButton>
      )}

      {/* Next arrow */}
      {hasNext && (
        <IconButton
          aria-label={t('images.lightbox.next')}
          onClick={(e) => { e.stopPropagation(); onNext?.(); }}
          sx={{
            position: 'absolute', right: 16, color: 'white',
            backgroundColor: 'rgba(0,0,0,0.5)',
            '&:hover': { backgroundColor: 'rgba(0,0,0,0.7)' },
            zIndex: 1,
          }}
        >
          <NextIcon fontSize="large" />
        </IconButton>
      )}

      {/* Image — offline-first: a remote (non-local) URL is swapped for a blocked
          placeholder so opening the lightbox never issues an outbound request. */}
      <Box
        component="img"
        src={guardedMediaSrc(imageUrl)}
        alt={imageName}
        onClick={(e) => e.stopPropagation()}
        sx={{
          maxWidth: '90vw',
          maxHeight: '90vh',
          objectFit: 'contain',
          cursor: 'default',
          borderRadius: 1,
        }}
      />
    </Box>
  );
};

export default ImageLightbox;
