// frontend/src/api/promptWandService.js
// The prompt wand's rewrites (components/common/PromptWandButton.jsx). Each
// resolves to { prompts, changed }, one prompt per input in order.

import { BASE_URL, handleResponse } from "./apiClient";

const postJson = async (path, body) => {
  const response = await fetch(`${BASE_URL}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return handleResponse(response);
};

const unwrap = (res) => res?.data || res || {};

// The stills rewrite for the model's family (backend/services/prompt_wand.py).
export const rewriteImagePrompts = async (prompts, { model, style, guidance } = {}) =>
  unwrap(await postJson("/batch-image/rewrite-prompt", {
    prompts,
    model: model || "auto",
    style: style || "",
    director_guidance: guidance || undefined,
  }));

// The Video Director's rewrite; style is the prompt style and look it honors.
export const rewriteVideoPrompts = async (prompts, { style, guidance } = {}) =>
  unwrap(await postJson("/batch-video/rewrite-prompt", {
    prompts,
    style: style || "",
    director_guidance: guidance || undefined,
  }));

// The Audio Foundry tag rewriter (/audio-foundry/rewrite-music-prompt), one
// prompt at a time; a fallback answer means no model rewrote it.
export const rewriteMusicPrompts = async (prompts, { instrumental } = {}) => {
  const out = await Promise.all(prompts.map((text) =>
    postJson("/audio-foundry/rewrite-music-prompt", { text, instrumental: Boolean(instrumental) })));
  const rewritten = out.map((r, i) => (!r?.fallback && r?.style_prompt ? r.style_prompt : prompts[i]));
  return { prompts: rewritten, changed: rewritten.filter((p, i) => p !== prompts[i]).length };
};
