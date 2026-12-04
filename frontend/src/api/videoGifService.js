// Calls the Video to GIF endpoints. The backend runs ffmpeg and registers
// the GIF as a new Document, so the page only sends options and shows it.
import axios from "axios";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";

// Ranges and defaults for each option, from GIF_LIMITS on the backend.
export const getGifLimits = async () => {
  const res = await axios.get(`${API_BASE}/video-gif/limits`);
  return res.data?.data || res.data;
};

// The video's facts, the settings suited to it (with the measured bytes per
// pixel per frame for a size estimate), and its crop and size choices.
export const probeVideoForGif = async (documentId) => {
  const res = await axios.get(`${API_BASE}/video-gif/probe`, { params: { document_id: documentId } });
  return res.data?.data || res.data;
};

export const convertVideoToGif = async ({ documentId, start, duration, fps, width, aspect, loop }) => {
  const res = await axios.post(
    `${API_BASE}/video-gif/convert`,
    { document_id: documentId, start, duration, fps, width, aspect, loop },
    // The backend caps one conversion at a few seconds of work; the margin
    // covers a slow disk or a busy CPU.
    { timeout: 240_000 },
  );
  return res.data?.data || res.data;
};
