// frontend/src/utils/videoPromptControls.js
//
// Whether the Motion chips and the Prompt style on the Video Generator reach
// the render, so each control says when it does nothing.
//
// What the render does (backend):
// - Text and Image input: the render adds the Prompt style's words and the
//   Motion chip's phrase (prompt_enhancer, level "picks") unless Settings >
//   Verbatim prompts is on (comfyui_video_generator). Exact text leaves the
//   style's words out. The batch worker also turns the Director off under
//   Verbatim; the Director and the Storyboard step read the style on their
//   own, Storyboard even under Verbatim (batch_video_generator).
// - References input: the board compiles before queuing; the compiler keeps
//   the motion strength under Verbatim and drops the style under Verbatim or
//   Exact text (batch_video_generation_api).

import { translate } from "../i18n";

/**
 * @param {object} args
 * @param {boolean} args.verbatimPrompts  Settings > Verbatim prompts, as the backend reports it
 * @param {"text"|"image"|"references"} args.inputMode
 * @param {boolean} [args.fidelityMode]  the Exact text chip
 * @param {boolean} [args.directorMode]
 * @param {boolean} [args.storyboardMode]
 * @returns {{motion: {active: boolean, note: string}, style: {active: boolean, note: string}}}
 */
export function promptControlsState({
  verbatimPrompts,
  inputMode,
  fidelityMode = false,
  directorMode = false,
  storyboardMode = false,
}) {
  const references = inputMode === "references";

  let motion;
  if (verbatimPrompts && !references) motion = { active: false, note: translate("messages.videoPromptControls.verbatim") };
  else motion = { active: true, note: references ? translate("messages.videoPromptControls.viaReferenceCompiler") : translate("messages.videoPromptControls.viaPromptEnhancer") };

  const storyboardReads = storyboardMode && inputMode === "text";
  const directorReads = directorMode && !verbatimPrompts && !references;
  const renderReads = !verbatimPrompts && !fidelityMode;
  let style;
  if (renderReads || storyboardReads || directorReads) {
    style = { active: true, note: "" };
  } else if (verbatimPrompts) {
    style = { active: false, note: translate("messages.videoPromptControls.styleVerbatim") };
  } else {
    style = { active: false, note: translate("messages.videoPromptControls.styleExactText") };
  }
  return { motion, style };
}
