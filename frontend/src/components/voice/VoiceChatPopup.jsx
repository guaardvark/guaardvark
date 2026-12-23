import React, { useEffect, useState, useRef } from 'react';
import PropTypes from 'prop-types';
import {
  Box,
  Typography,
  IconButton,
  Paper,
  Chip,
  Divider,
  Tooltip,
  CircularProgress,
  useTheme,
} from '@mui/material';
import {
  Close as CloseIcon,
  Mic as MicIcon,
  MicOff as MicOffIcon,
  VolumeUp as VolumeUpIcon,
  GraphicEq as GraphicEqIcon,
} from '@mui/icons-material';
import { keyframes } from '@mui/material/styles';
import { useUiTranslation } from '../../i18n';
import voiceService from '../../api/voiceService';

const BARS = 40;
// The bands a voice uses, about 0 to 7.5 kHz of the 24 kHz the analyser covers.
const VOICE_BANDS = 80;

/** The loudness of the reply being played, as one level per bar. */
const spokenLevels = () => {
  const bands = voiceService.getTTSAudioLevels().slice(0, VOICE_BANDS);
  const perBar = VOICE_BANDS / BARS;
  return Array.from({ length: BARS }, (_, bar) => {
    const part = bands.slice(bar * perBar, (bar + 1) * perBar);
    return part.length ? Math.max(...part) : 0;
  });
};

// Animations
const pulseAnimation = keyframes`
  0% { transform: scale(1); opacity: 1; }
  50% { transform: scale(1.05); opacity: 0.9; }
  100% { transform: scale(1); opacity: 1; }
`;

const glowAnimation = keyframes`
  0% { box-shadow: 0 0 5px rgba(25, 118, 210, 0.3); }
  50% { box-shadow: 0 0 20px rgba(25, 118, 210, 0.8); }
  100% { box-shadow: 0 0 5px rgba(25, 118, 210, 0.3); }
`;

/**
 * VoiceChatPopup - Draggable popup window for voice chat with dual waveforms
 *
 * Features:
 * - Draggable window (like System Metrics)
 * - Input waveform (user speech)
 * - Output waveform (AI TTS response)
 * - Voice activity detection visualization
 * - Processing status indicators
 * - Segment count and stats
 */
const VoiceChatPopup = ({
  open,
  onClose,
  isListening,
  onToggleListening,
  audioLevels = [],
  speechDetected = false,
  segmentCount = 0,
  processingQueue = 0,
  waveformActive = false,
  currentVolume = 0,
}) => {
  const { t } = useUiTranslation();
  const theme = useTheme();

  // Dragging state
  const [isDragging, setIsDragging] = useState(false);
  const [position, setPosition] = useState({ x: 100, y: 100 });
  const [dragOffset, setDragOffset] = useState({ x: 0, y: 0 });
  const modalRef = useRef(null);

  // The spoken reply, read from the audio element that plays it
  const [aiSpeaking, setAiSpeaking] = useState(false);
  const [outputLevels, setOutputLevels] = useState([]);

  // Handle drag start
  const handleMouseDown = (e) => {
    if (e.target.closest('.no-drag')) return; // Don't drag if clicking buttons

    setIsDragging(true);
    setDragOffset({
      x: e.clientX - position.x,
      y: e.clientY - position.y,
    });
  };

  // Handle drag move
  useEffect(() => {
    const handleMouseMove = (e) => {
      if (isDragging) {
        setPosition({
          x: e.clientX - dragOffset.x,
          y: e.clientY - dragOffset.y,
        });
      }
    };

    const handleMouseUp = () => {
      setIsDragging(false);
    };

    if (isDragging) {
      document.addEventListener('mousemove', handleMouseMove);
      document.addEventListener('mouseup', handleMouseUp);
    }

    return () => {
      document.removeEventListener('mousemove', handleMouseMove);
      document.removeEventListener('mouseup', handleMouseUp);
    };
  }, [isDragging, dragOffset]);

  // Follow the reply's sound while the window is open
  useEffect(() => {
    if (!open) return undefined;
    let frame;
    const follow = () => {
      const playing = voiceService.getIsTTSPlaying();
      setAiSpeaking(playing);
      if (playing) setOutputLevels(spokenLevels());
      frame = requestAnimationFrame(follow);
    };
    follow();
    return () => cancelAnimationFrame(frame);
  }, [open]);

  // Determine current waveform state
  const getCurrentWaveformState = () => {
    // The user's own speech wins over a reply still playing.
    if (speechDetected || !aiSpeaking) {
      return {
        levels: audioLevels.length > 0 ? audioLevels : new Array(BARS).fill(0),
        active: isListening && speechDetected,
        color: theme.palette.error.main,
        label: t('voice.popup.yourVoice'),
        icon: MicIcon,
        initializing: isListening && !waveformActive
      };
    } else {
      return {
        levels: outputLevels,
        active: true,
        color: theme.palette.success.main,
        label: t('voice.popup.aiSpeaking'),
        icon: VolumeUpIcon,
        initializing: false
      };
    }
  };

  const waveformState = getCurrentWaveformState();

  // Don't render if not open (AFTER all hooks)
  if (!open) return null;

  return (
    <Paper
      ref={modalRef}
      sx={{
        position: 'fixed',
        left: position.x,
        top: position.y,
        width: 400,
        maxHeight: '80vh',
        overflow: 'auto',
        zIndex: 1300,
        cursor: isDragging ? 'grabbing' : 'grab',
        boxShadow: theme.shadows[10],
        border: `2px solid ${isListening ? theme.palette.primary.main : theme.palette.divider}`,
        animation: isListening ? `${glowAnimation} 2s ease-in-out infinite` : 'none',
      }}
      onMouseDown={handleMouseDown}
    >
      {/* Header */}
      <Box
        sx={{
          p: 2,
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          backgroundColor: theme.palette.mode === 'dark' ? 'grey.900' : 'primary.main',
          color: theme.palette.mode === 'dark' ? 'white' : 'white',
          borderBottom: 1,
          borderColor: 'divider',
        }}
      >
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          <GraphicEqIcon />
          <Typography variant="h6" sx={{ fontSize: '1rem', fontWeight: 'bold' }}>
            {t('voice.popup.title')}
          </Typography>
        </Box>
        <IconButton
          onClick={onClose}
          size="small"
          className="no-drag"
          sx={{ color: 'white' }}
        >
          <CloseIcon fontSize="small" />
        </IconButton>
      </Box>

      {/* Content */}
      <Box sx={{ p: 2 }}>
        {/* Status Bar */}
        <Box
          sx={{
            display: 'flex',
            gap: 1,
            mb: 2,
            flexWrap: 'wrap',
            p: 1,
            backgroundColor: theme.palette.mode === 'dark' ? 'grey.900' : 'grey.50',
            borderRadius: 1,
          }}
        >
          <Chip
            label={isListening ? t('voice.popup.listeningChip') : t('voice.popup.idleChip')}
            size="small"
            color={isListening ? 'success' : 'default'}
            icon={isListening ? <MicIcon /> : <MicOffIcon />}
          />
          {speechDetected && (
            <Chip
              label={t('voice.popup.speakingChip')}
              size="small"
              color="error"
              sx={{
                animation: `${pulseAnimation} 1s ease-in-out infinite`,
              }}
            />
          )}
          {segmentCount > 0 && (
            <Chip
              label={t('voice.popup.sent', { count: segmentCount })}
              size="small"
              color="primary"
              variant="outlined"
            />
          )}
          {processingQueue > 0 && (
            <Chip
              label={t('voice.popup.processing', { count: processingQueue })}
              size="small"
              color="warning"
              icon={<CircularProgress size={12} sx={{ color: 'inherit' }} />}
            />
          )}
        </Box>

        <Divider sx={{ my: 2 }} />

        {/* Unified Waveform - Shows input or output */}
        <Box sx={{ mb: 2 }}>
          {/* Header */}
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 1 }}>
            {React.createElement(waveformState.icon, {
              sx: {
                fontSize: '1rem',
                color: waveformState.active ? waveformState.color : 'text.secondary',
                animation: waveformState.active ? `${pulseAnimation} 2s ease-in-out infinite` : 'none'
              }
            })}
            <Typography
              variant="caption"
              sx={{
                fontWeight: 'bold',
                color: waveformState.active ? waveformState.color : 'text.secondary'
              }}
            >
              {waveformState.label}
            </Typography>
            {waveformState.active && (
              <Chip
                label={t('voice.popup.activeChip')}
                size="small"
                sx={{
                  height: 16,
                  fontSize: '0.6rem',
                  backgroundColor: waveformState.color,
                  color: 'white',
                  animation: `${pulseAnimation} 1.5s ease-in-out infinite`
                }}
              />
            )}
          </Box>

          {/* Waveform */}
          <Box
            sx={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              gap: 0.3,
              height: 100,
              px: 2,
              backgroundColor: theme.palette.mode === 'dark' ? 'grey.900' : 'grey.100',
              borderRadius: 1,
              border: 1,
              borderColor: waveformState.active ? waveformState.color : 'divider',
              position: 'relative',
              overflow: 'hidden',
              boxShadow: waveformState.active ? `0 0 10px ${waveformState.color}40` : 'none',
            }}
          >
            {waveformState.levels.map((level, index) => (
              <Box
                key={index}
                sx={{
                  width: 3,
                  height: `${Math.max(10, level * 100)}%`,
                  maxHeight: '100%',
                  backgroundColor: waveformState.active ? waveformState.color : theme.palette.grey[400],
                  borderRadius: 1,
                  transition: 'height 0.1s ease-out',
                  opacity: waveformState.active ? 0.7 + (level * 0.3) : 0.3,
                }}
              />
            ))}

            {/* Initializing overlay */}
            {waveformState.initializing && (
              <Box
                sx={{
                  position: 'absolute',
                  top: '50%',
                  left: '50%',
                  transform: 'translate(-50%, -50%)',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 1,
                  backgroundColor: theme.palette.mode === 'dark' ? 'rgba(0,0,0,0.7)' : 'rgba(255,255,255,0.9)',
                  px: 2,
                  py: 1,
                  borderRadius: 1,
                }}
              >
                <CircularProgress size={16} />
                <Typography variant="caption" sx={{ fontSize: '0.7rem' }}>
                  {t('voice.popup.initializing')}
                </Typography>
              </Box>
            )}

            {/* Idle state */}
            {!waveformState.active && !waveformState.initializing && (
              <Box
                sx={{
                  position: 'absolute',
                  top: '50%',
                  left: '50%',
                  transform: 'translate(-50%, -50%)',
                }}
              >
                <Typography
                  variant="caption"
                  sx={{
                    fontSize: '0.7rem',
                    color: 'text.secondary',
                    fontStyle: 'italic'
                  }}
                >
                  {isListening ? t('voice.popup.listening') : t('voice.popup.clickToStart')}
                </Typography>
              </Box>
            )}
          </Box>
        </Box>

        <Divider sx={{ my: 2 }} />

        {/* Controls */}
        <Box sx={{ display: 'flex', gap: 1, justifyContent: 'center' }}>
          <Tooltip title={isListening ? t('voice.popup.stopListening') : t('voice.popup.startListening')}>
            <IconButton
              onClick={onToggleListening}
              className="no-drag"
              sx={{
                width: 60,
                height: 60,
                backgroundColor: isListening ? 'error.main' : 'primary.main',
                color: 'white',
                '&:hover': {
                  backgroundColor: isListening ? 'error.dark' : 'primary.dark',
                },
                animation: isListening ? `${pulseAnimation} 2s ease-in-out infinite` : 'none',
              }}
            >
              {isListening ? <MicIcon /> : <MicOffIcon />}
            </IconButton>
          </Tooltip>
        </Box>

        {/* Stats */}
        <Box
          sx={{
            mt: 2,
            p: 1,
            backgroundColor: theme.palette.mode === 'dark' ? 'grey.900' : 'grey.50',
            borderRadius: 1,
          }}
        >
          <Typography variant="caption" sx={{ display: 'block', fontSize: '0.7rem', color: 'text.secondary' }}>
            {t('voice.popup.volume', { level: (currentVolume * 100).toFixed(1) })}
          </Typography>
          <Typography variant="caption" sx={{ display: 'block', fontSize: '0.7rem', color: 'text.secondary' }}>
            {t('voice.popup.status', {
              status: isListening
                ? (speechDetected ? t('voice.popup.detectingSpeech') : t('voice.popup.listeningForSpeech'))
                : t('voice.popup.inactive'),
            })}
          </Typography>
        </Box>

        {/* Help Text */}
        <Typography
          variant="caption"
          sx={{
            display: 'block',
            mt: 2,
            fontSize: '0.65rem',
            color: 'text.secondary',
            fontStyle: 'italic',
            textAlign: 'center'
          }}
        >
          {t('voice.popup.help')}
        </Typography>
      </Box>
    </Paper>
  );
};

VoiceChatPopup.propTypes = {
  open: PropTypes.bool,
  onClose: PropTypes.func,
  isListening: PropTypes.bool,
  onToggleListening: PropTypes.func,
  audioLevels: PropTypes.arrayOf(PropTypes.number),
  speechDetected: PropTypes.bool,
  segmentCount: PropTypes.number,
  processingQueue: PropTypes.number,
  waveformActive: PropTypes.bool,
  currentVolume: PropTypes.number,
};

export default VoiceChatPopup;
