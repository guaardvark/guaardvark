// Calls the bridge clip endpoints (backend/api/clip_bridge_api.py).
import axios from "axios";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";
const BASE = `${API_BASE}/clip-bridge`;

// File URLs arrive as /api/clip-bridge/<id>/file/<name>; put the API's host in front.
export const bridgeFileUrl = (url) => (url ? `${API_BASE.replace(/\/api\/?$/, "")}${url}` : null);

// { bridges: [...], choices: { model, sizes: {<ratio>: {<size>: {width, height, estimate}}}, seconds, lead_frames, tail_frames, fps } }
export const listBridges = async () => (await axios.get(BASE)).data;

// { name, document_id, width, height, duration_s, fps, ratio, sizes: {<size>: {width, height, estimate: {seconds, measured}}} }
export const probeBridgeClip = async (documentId) => (await axios.get(`${BASE}/probe`, { params: { clip: documentId } })).data;

// clipA and clipB are library document ids. `loras` is the picked LoRAs and text
// encoder as the backend stores them ({ video_adapters, video_text_encoder }, each
// only when set). The bridge comes back with status "running".
export const createBridge = async ({ clipA, clipB, prompt, size, evenTone, loras }) =>
  (await axios.post(BASE, {
    clip_a: clipA, clip_b: clipB, prompt: prompt || undefined, size: size || undefined, even_tone: evenTone || undefined,
    ...(loras || {}),
  })).data;

// The prompt box's wand (POST /clip-bridge/write): the person's words and the two
// end pictures written into a prompt. Resolves to { prompts, changed } (plus
// `variations` for that direction), the shape PromptWandButton expects.
export const writeBridgePrompt = async ({ clipA, clipB }, prompts, { direction, instruction } = {}) =>
  (await axios.post(`${BASE}/write`, {
    clip_a: clipA, clip_b: clipB, prompts, direction: direction || undefined, instruction: instruction || undefined,
  })).data;

export const getBridge = async (id) => (await axios.get(`${BASE}/${id}`)).data;
export const stopBridge = async (id) => (await axios.post(`${BASE}/${id}/stop`)).data;
export const deleteBridge = async (id) => (await axios.delete(`${BASE}/${id}`)).data;
