# Long takes: how other projects keep a long generation continuous

Notes from reading other projects' code and papers, written to guide the work
on Long Take joins (see [DIAGNOSIS.md](DIAGNOSIS.md)). Read 2026-12. Nothing
here was run: Guaardvark's long take was not rendered while this was written,
and no claim below about how a technique looks has been checked on its output.

**No code from any of these projects is in this repository.** Where a project's
code was read, it was read to learn how the technique works; what was built is
written for this codebase. Licenses are listed so the next contributor knows
which sources may never be copied from.

"Fits 16 GB" means: alongside what a long take already loads (the Wan 2.2 14B
image-to-video experts as GGUF, the text encoder, the VAE), on one 16 GB card.

## Summary

| Idea | Source | Fits 16 GB | Used here |
|---|---|---|---|
| Per-expert pin strength (layout pass pinned harder than the detail pass) | ComfyUI-Wan22FMLF | yes, no new model | built: `pin_strength`, `pin_strength_low` |
| A conditioning strength written as mask = 1 - strength | LTX-Video nodes, Wan22FMLF | yes | built: per-row `strength` in the keyframe node |
| Degrade a still toward video (codec pass, noise) before conditioning on it | LTX-Video preprocess, WanVideoWrapper noise augmentation | yes, CPU | built: `pin_soften`, `pin_grain`, `pin_crf` |
| Fuse windows over their overlap only; keep window edges off the pins | ComfyUI core, WanVideoWrapper | yes | exposed: `window` override, lab variants |
| Condition on several frames of real motion, not one frame | SkyReels-V2, Wan Animate, VACE, Guaardvark's own bridge | yes | built in part: `pin_lead_frames` |
| Flow-based re-synthesis of frames at a join | RIFE, FILM | yes | built on CPU flow: `join_repair_frames`; RIFE in the graph proposed |
| Error-recycling LoRA for long image-to-video | Stable Video Infinity | likely, needs a LoRA download | not built, proposed |
| Autoregressive models made for length | FramePack, SkyReels-V2 DF, Self-Forcing | varies, each a new model | not built |

## Context windows and sliding windows

### ComfyUI core: context windows

- Code: <https://github.com/comfyanonymous/ComfyUI/blob/master/comfy/context_windows.py>,
  <https://github.com/comfyanonymous/ComfyUI/blob/master/comfy_extras/nodes_context_windows.py>
- License: GPL-3.0. Read only; nothing may be copied into this MIT repository.
- What it does about joins: a clip longer than the model's window is denoised
  as overlapping windows at every step, and the windows' predictions are
  averaged with a weight per position. `pyramid` weights rise by one per latent
  step from each end of a window, so a window's edge counts least. Newer
  versions add `overlap-linear` (weights ramp only inside the overlap, full
  weight elsewhere; its source credits WanVideoWrapper). The static schedule
  starts a window every `length - overlap` latent steps and slides the last one
  back to end on the last step. Conditioning that has a time axis (the pinned
  pictures and their mask) is sliced per window.
- The Wan node takes frames and converts them: length 81 is 21 latent steps,
  overlap 44 is 11, so a window starts every 10 steps, which is 40 frames.
  **That is exactly Guaardvark's pin spacing**, so with the declared window
  every pin sits on the first step of one window, the last step of another,
  or both (`long_take_seams.pin_layout` computes this).
- `retain_first_frame` copies the take's first conditioning step into every
  window's first position. For a camera move that would pull every window
  back toward the opening picture; Guaardvark leaves it off.
- The current source also has a `causal_window_fix` (a window that does not
  start the clip is given the latent step before it, stripped again after the
  model runs) and a sequential mode. The Wan node does not expose either as an
  input in the snapshot this repository tests against (ComfyUI 0.34 to 0.46),
  so whether the installed version applies the fix was not determined.
- Cost: none beyond what a long take already uses.
- Adopted: the `window` setting can now be changed on a take; the lab renders
  overlap 40 (window edges off the pins) and the `overlap-linear` fuse.

### kijai/ComfyUI-WanVideoWrapper

- Code: <https://github.com/kijai/ComfyUI-WanVideoWrapper> (`nodes.py`, `context_windows/context.py`)
- License: Apache-2.0.
- What it does about joins: its own context windows, default overlap 16
  frames with a `linear` fuse (ramps at window edges only) or `pyramid`; FreeNoise
  on by default. Its README shows 1025 frames from 81-frame windows with 16
  overlap on the 1.3B model.
- For conditioning pictures it offers `start_latent_strength` and
  `end_latent_strength` (the encoded picture is multiplied, described as
  allowing more motion at lower values), `noise_aug_strength` (noise added to
  the picture before encoding, described as helping motion and sharpness) and
  a `temporal_mask` input.
- An issue there reports contrast rising over time when a Wan 2.2 take is
  looped through the same picture:
  <https://github.com/kijai/ComfyUI-WanVideoWrapper/issues/1541>. It matches the
  tone step Guaardvark's tone correction was written for.
- Cost: adopting the wrapper would replace the stock sampling path the product
  uses. Not adopted; the ideas (soft conditioning, noise on the still) were.

### FreeNoise

- Paper: <https://arxiv.org/abs/2310.15169>; code <https://github.com/AILab-CVC/FreeNoise>
- License: the repository states research and non-commercial use only. Never
  a source of code.
- Idea: frames beyond the trained length reuse the first window's noise,
  shuffled locally, so far-apart windows start from correlated noise; windows
  are fused with a weight that favors their middle. ComfyUI's implementation
  is what Guaardvark already runs (`freenoise: true`).
- Nothing to adopt; already in use.

### FIFO-Diffusion and FreeLong (papers)

- FIFO-Diffusion: <https://arxiv.org/abs/2405.11473>. A queue of frames at
  rising noise levels is denoised diagonally, one frame leaving per step; it
  needs a model that tolerates mixed noise levels in one window. Not usable
  with the stock Wan sampler without changing how it samples.
- FreeLong: <https://arxiv.org/abs/2407.19918>, code
  <https://github.com/aniki-ly/FreeLong> (MIT). Blends low temporal
  frequencies from attention over the whole video with high frequencies from
  local windows, so layout stays global while detail stays local. It patches
  the model's temporal attention (built for UNet video models); a Wan port
  would be new research. The split it makes, layout versus detail, is the same
  one the per-expert pin strength uses.

## Keyframe and first/last-frame conditioning

### ComfyUI's Wan nodes

- Code: <https://github.com/comfyanonymous/ComfyUI/blob/master/comfy_extras/nodes_wan.py>
- License: GPL-3.0. Read only.
- `WanFirstLastFrameToVideo` puts the pictures over a gray video, encodes it,
  and writes a mask that is 0 on the first frame's four slots and on the last
  frames. Guaardvark's keyframe node builds the same thing at any frame. The
  model code (`WAN21.concat_cond` in
  <https://github.com/comfyanonymous/ComfyUI/blob/master/comfy/model_base.py>)
  turns the mask into `1 - mask`, resizes it and hands it to the model as
  numbers, so a value between 0 and 1 reaches the model. Whether the Wan
  experts were ever trained on such values was not established; assume not.
- `WanAnimateToVideo` continues a previous clip from its last frames
  (`continue_motion`, 5 frames by default): several frames of real motion, not
  one still, carry a clip into the next.

### ComfyUI-Wan22FMLF (first, middle and last frame for Wan 2.2)

- Code: <https://github.com/wallen0322/ComfyUI-Wan22FMLF> (`wan_first_middle_last.py`)
- License: none found in the repository when checked (no LICENSE file at the
  expected path). Treated as unlicensed: nothing copied.
- What it does about joins: it gives the two Wan 2.2 experts different
  conditioning. Its defaults pin the middle frame at strength 0.8 for the
  high-noise expert and 0.2 for the low-noise expert, written as mask =
  1 - strength, and at strength 0 it leaves the picture out for that expert.
- Why it matters here: the high-noise expert decides layout and motion, the
  low-noise expert draws texture. Pinning the first hard and the second
  softly asks the take to pass through the keyframe's composition without
  copying the still's pixels, which is the sharpness and tone step at a join.
- Cost: none; a second conditioning node (one more VAE encode of the pinned
  frames).
- Adopted as `pin_strength` and `pin_strength_low`, in Guaardvark's own node and
  graph builder.

### LTX-Video keyframe conditioning

- Code: <https://github.com/comfyanonymous/ComfyUI/blob/master/comfy_extras/nodes_lt.py>
  (ComfyUI's LTX nodes, GPL-3.0, read only); model: <https://github.com/Lightricks/LTX-Video>
- What it does about joins: every guide frame has a `strength`, written as a
  noise mask of 1 - strength. Its
  `LTXVPreprocess` node passes a still through one frame of H.264 (CRF 35 by
  default) before it is used, because a clean still does not look like a
  frame of the compressed video the model learned from.
- Cost: LTX itself would be another model. The two ideas cost nothing.
- Adopted: `pin_crf` (the codec pass, on the CPU with ffmpeg), `pin_soften` and
  `pin_grain`. Wan was not trained with this, so the effect is unknown until
  rendered.

### Wan VACE extension and joining

- Model: <https://github.com/ali-vilab/VACE>; helper nodes for joins:
  <https://github.com/stuttlepress/ComfyUI-Wan-VACE-Prep>; ComfyUI's
  `WanVaceToVideo` in the file above.
- What it does about joins: VACE takes a control video and a mask, so a join
  is made by giving it a run of real frames from each side and masking the
  frames between. Motion carries across because the model sees motion on both
  sides.
- Cost: VACE is a separate model download that the product does not ship. Its
  memory use on a 16 GB card was not measured.
- Not adopted (new model). Guaardvark's bridge (`backend/services/clip_bridge.py`)
  already uses the same idea with the image-to-video experts: 9 lead frames
  and 8 tail frames pinned.

## Autoregressive and diffusion-forcing models

### SkyReels-V2 (diffusion forcing)

- Code: <https://github.com/SkyworkAI/SkyReels-V2>; paper <https://arxiv.org/abs/2504.13074>
- License: the repository's license file says "other"; read its terms before
  any use.
- What it does about joins: each chunk is conditioned on the last
  `overlap_history` frames of the one before (17 recommended), with noise
  added to that history (`addnoise_condition 20`) so the model does not copy
  its own errors forward. Seventeen frames is five latent steps of motion.
- Cost: a different model (1.3B or 14B at 540P or 720P). Its README says peak
  memory falls with `base_num_frames`. Not measured here.
- Not adopted (new model). Two ideas carried over: give the model more than
  one frame at a join (`pin_lead_frames`), and make the conditioning slightly
  imperfect (`pin_grain`).

### FramePack

- Code: <https://github.com/lllyasviel/FramePack> (Apache-2.0); project page
  <https://lllyasviel.github.io/frame_pack_gitpage/>
- What it does about joins: it predicts the next section from a packed
  history in which older frames take fewer tokens, so context stays a fixed
  size at any length, and it samples in an order meant to stop drift
  (anti-drifting sampling). There are no keyframes to join at.
- Cost: its README gives 6 GB as the minimum for a one-minute video. It is a
  HunyuanVideo-based model, a new download, and it does not take keyframes
  along the way, which is how a long take is steered.
- Not adopted.

### Self-Forcing

- Code: <https://github.com/guandeh17/Self-Forcing>; page <https://self-forcing.github.io/>
- What it does about joins: trains an autoregressive model on its own
  rollouts, so what it sees at inference matches training; there is no join
  because generation is one stream.
- Cost: its README asks for a 24 GB card, and it is a different model with
  its own weights.
- Not adopted (new model, more memory).

### Stable Video Infinity

- Code: <https://github.com/vita-epfl/Stable-Video-Infinity> (MIT); paper
  <https://arxiv.org/abs/2510.09212>; a branch targets Wan 2.2
  (<https://github.com/vita-epfl/Stable-Video-Infinity/tree/svi_wan22>).
- What it does about joins: LoRAs trained by feeding the model its own errors
  (error recycling), so a clip started from the end of the last one does not
  degrade; its README shows community takes of 40 to 60 seconds without color
  drift.
- Cost: LoRA files for the experts already loaded, so likely within 16 GB.
  Its README says the LoRA needs its own padding of the conditioning and does
  not work in an unmodified Wan workflow.
- Not adopted: it needs a download (not allowed in product code) and a change
  to how conditioning is padded. The most promising thing not built; see the
  report's proposals.

## Frame interpolation at joins

- RIFE: <https://github.com/hzwer/Practical-RIFE> (MIT). ComfyUI nodes:
  <https://github.com/Fannovel16/ComfyUI-Frame-Interpolation> (MIT), which the
  product already installs and runs after the decode (`interpolation_multiplier`).
- FILM: <https://github.com/google-research/frame-interpolation> (Apache-2.0),
  made for large motion between two stills.
- What they do about joins: an interpolation network makes the frames between
  two given frames along estimated motion. Dropping the frames around a join
  and re-making them from the frames on either side removes a one-frame
  defect and evens the motion across it.
- Cost: RIFE is small and already on the machine inside ComfyUI. FILM would be
  a new model.
- Adopted in part: `join_repair_frames` does this on the CPU with OpenCV's dense
  optical flow, because product code outside ComfyUI has no interpolation
  network and may not download one. Doing it with the RIFE node in the graph
  is proposed, not built.

## How commercial tools describe it

Vendors do not publish methods; these are descriptions of features.

- Runway: image-to-video takes a first frame; first and last frame
  ("keyframes") is a separate mode. ComfyUI's partner node documents the
  inputs: <https://docs.comfy.org/built-in-nodes/RunwayFirstLastFrameNode>.
  A third-party guide's advice on morphing joins is to bring the two
  keyframes closer: <https://www.3dart.it/en/runway-tutorial-05-camera-keyframes/>.
- Kling: "extend" continues a clip, and start and end frames join clips; a
  third-party guide describes chaining the last frame of one clip as the
  start of the next: <https://www.dreamdrive.ai/learn/kling/kling-extend-video-guide/>.

Nothing to adopt beyond what the open projects show. The advice to keep
neighboring keyframes close is what `max_pin_gap` already does.

## What this changes in the picture of the problem

1. A pinned still is not a video frame. Two independent projects treat the
   picture before conditioning on it (LTX's codec pass, WanVideoWrapper's
   noise), and one pins the detail pass more softly than the layout pass.
   All three point at the same visible defect: the keyframe's own sharpness
   and tone arriving in one frame.
2. One frame carries position but not velocity. The projects that join clips
   well hand over several frames (SkyReels 17, Wan Animate 5, VACE a run on
   each side, Guaardvark's bridge 9 and 8).
3. Window edges are where a windowed sampler is weakest, and Guaardvark's
   pins sit on them by arithmetic, not by choice.
