// Calls the Video to GIF endpoints. The backend runs ffmpeg and registers
// the GIF as a new Document, so the page only sends options and shows it.
import axios from "axios";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";

// Ranges and defaults for each option, from GIF_LIMITS on the backend.
export const getGifLimits = async () => {
  const res = await axios.get(`${API_BASE}/video-gif/limits`);
  return res.data?.data || res.data;
};

export const convertVideoToGif = async ({ documentId, start, duration, fps, width, loop }) => {
  const res = await axios.post(
    `${API_BASE}/video-gif/convert`,
    { document_id: documentId, start, duration, fps, width, loop },
    // The backend caps one conversion at a few seconds of work; the margin
    // covers a slow disk or a busy CPU.
    { timeout: 240_000 },
  );
  return res.data?.data || res.data;
};
