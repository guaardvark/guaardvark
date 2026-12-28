// frontend/src/api/upscalingService.js
// API service for the Upscaling plugin

import { BASE_URL as API_BASE_URL, handleResponse } from "./apiClient";
import { translate } from "../i18n";

const BASE_URL = `${API_BASE_URL}/upscaling`;

export const getHealth = async () => {
  const response = await fetch(`${BASE_URL}/health`, { method: "GET" });
  return handleResponse(response);
};

// { starts_on_job }: whether submitting a job starts the service while it is down.
export const getAutostart = async () => {
  const response = await fetch(`${BASE_URL}/autostart`, { method: "GET" });
  return handleResponse(response);
};

export const getModels = async () => {
  const response = await fetch(`${BASE_URL}/models`, { method: "GET" });
  return handleResponse(response);
};

// The Python packages Face Enhancement runs on: { installed, missing, is_installing, status, error }.
export const getFaceEnhancePackages = async () => {
  const response = await fetch(`${BASE_URL}/face-enhance/packages/status`);
  return handleResponse(response);
};

// Start installing them; follow the install with getFaceEnhancePackages.
export const installFaceEnhancePackages = async () => {
  const response = await fetch(`${BASE_URL}/face-enhance/packages/install`, { method: "POST" });
  return handleResponse(response);
};

export const downloadModel = async (modelName) => {
  const response = await fetch(`${BASE_URL}/models/download`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model: modelName }),
  });
  return handleResponse(response);
};

export const uploadAndUpscale = async (file, options = {}) => {
  const formData = new FormData();
  formData.append("file", file);
  if (options.model) formData.append("model", options.model);
  if (options.scale) formData.append("scale", String(options.scale));
  if (options.target_width) formData.append("target_width", String(options.target_width));
  if (options.two_pass) formData.append("two_pass", "true");
  if (options.face_enhance) formData.append("face_enhance", "true");
  if (options.double_fps) formData.append("double_fps", "true");
  if (options.sharpen !== undefined) formData.append("sharpen", String(options.sharpen));
  if (options.denoise_strength !== undefined) formData.append("denoise_strength", String(options.denoise_strength));

  const response = await fetch(`${BASE_URL}/upload`, {
    method: "POST",
    body: formData,
  });
  return handleResponse(response);
};

// Upload a video without starting it. Resolves to the request a scheduled
// upscale sends later ({ request, filename }).
export const uploadForLater = async (file, options = {}) => {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("save_for_later", "true");
  if (options.model) formData.append("model", options.model);
  if (options.scale) formData.append("scale", String(options.scale));
  if (options.target_width) formData.append("target_width", String(options.target_width));
  if (options.two_pass) formData.append("two_pass", "true");
  if (options.face_enhance) formData.append("face_enhance", "true");
  if (options.double_fps) formData.append("double_fps", "true");
  if (options.sharpen !== undefined) formData.append("sharpen", String(options.sharpen));
  if (options.denoise_strength !== undefined) formData.append("denoise_strength", String(options.denoise_strength));
  const response = await fetch(`${BASE_URL}/upload`, { method: "POST", body: formData });
  const parsed = await handleResponse(response);
  return parsed?.data ?? parsed;
};

const appendImageOptions = (formData, options) => {
  if (options.model) formData.append("model", options.model);
  if (options.scale) formData.append("scale", String(options.scale));
  if (options.sharpen !== undefined) formData.append("sharpen", String(options.sharpen));
  if (options.denoise_strength !== undefined) {
    formData.append("denoise_strength", String(options.denoise_strength));
  }
  if (options.two_pass) formData.append("two_pass", "true");
  if (options.face_enhance) formData.append("face_enhance", "true");
};

// Single still — the backend holds the request open and returns the finished file.
export const upscaleImage = async (file, options = {}) => {
  const formData = new FormData();
  formData.append("file", file);
  appendImageOptions(formData, options);

  const response = await fetch(`${BASE_URL}/upscale/image`, {
    method: "POST",
    body: formData,
  });
  return handleResponse(response);
};

// Batch — one queued job covering every file, tracked alongside video jobs.
export const upscaleImages = async (files, options = {}) => {
  const formData = new FormData();
  files.forEach((file) => formData.append("files", file));
  appendImageOptions(formData, options);

  const response = await fetch(`${BASE_URL}/upscale/images`, {
    method: "POST",
    body: formData,
  });
  return handleResponse(response);
};

export const previewImage = async (blob, options = {}) => {
  const formData = new FormData();
  formData.append("file", blob, "preview.png");
  if (options.model) formData.append("model", options.model);
  if (options.scale) formData.append("scale", String(options.scale));
  if (options.sharpen !== undefined) formData.append("sharpen", String(options.sharpen));
  if (options.denoise_strength !== undefined) formData.append("denoise_strength", String(options.denoise_strength));
  if (options.two_pass) formData.append("two_pass", "true");
  if (options.face_enhance) formData.append("face_enhance", "true");

  const response = await fetch(`${BASE_URL}/preview`, {
    method: "POST",
    body: formData,
  });
  
  if (!response.ok) {
    let error;
    try {
      const data = await response.json();
      // The backend nests the text: {"error": {"code", "message"}}.
      error =
        data.error?.message ||
        (typeof data.error === "string" && data.error) ||
        data.message ||
        translate("messages.upscaling.previewFailed");
    } catch {
      error = response.statusText;
    }
    throw new Error(error);
  }
  
  const resultBlob = await response.blob();
  return URL.createObjectURL(resultBlob);
};

export const upscaleVideo = async (inputPath, options = {}) => {
  const response = await fetch(`${BASE_URL}/upscale/video`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      input_path: inputPath,
      output_path: options.output_path,
      model: options.model,
      scale: options.scale,
      suffix: options.suffix || "upscaled",
    }),
  });
  return handleResponse(response);
};

/**
 * Upscale a library image or video; the result is filed beside it.
 * @param {number} documentId
 * @param {{model?: string, scale?: number, target_width?: number}} [options] target_width: output long edge in px
 * @returns {Promise<Object>} image: {document_id, filename}; video: the queued job with output_file
 */
export const upscaleDocument = async (documentId, options = {}) => {
  const response = await fetch(`${BASE_URL}/upscale/document`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ document_id: documentId, ...options }),
  });
  return handleResponse(response);
};

export const listJobs = async () => {
  const response = await fetch(`${BASE_URL}/jobs`, { method: "GET" });
  return handleResponse(response);
};

export const getJob = async (jobId) => {
  const response = await fetch(`${BASE_URL}/jobs/${jobId}`, { method: "GET" });
  return handleResponse(response);
};

export const cancelJob = async (jobId) => {
  const response = await fetch(`${BASE_URL}/jobs/${jobId}`, { method: "DELETE" });
  return handleResponse(response);
};

export const clearFinishedJobs = async () => {
  const response = await fetch(`${BASE_URL}/jobs`, { method: "DELETE" });
  return handleResponse(response);
};

export default {
  getHealth,
  getModels,
  downloadModel,
  uploadAndUpscale,
  uploadForLater,
  upscaleImage,
  upscaleImages,
  upscaleVideo,
  upscaleDocument,
  listJobs,
  getJob,
  cancelJob,
  clearFinishedJobs,
  previewImage,
};
