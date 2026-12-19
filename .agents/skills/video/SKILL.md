---
name: video
description: >-
  Generate video clips on the user's own GPU through Guaardvark: text-to-video, image-to-video, first+last frame animation, clips with their own soundtrack and dialogue (MiniMax H3), lip-synced talking and singing shots from a picture and a voice clip, short looping animations, and batch runs. Use when the user asks to make, render, animate, or batch-generate video locally.
---

# Video with Guaardvark

Read `setup` first if the backend or the `comfyui` plugin state is unknown. Video needs an NVIDIA card: 6 GB for `wan22-5b`, 8 GB for `wan22-14b-i2v`, 16 GB or more for the other models. Clips take minutes, so every route is queued.

## Pick the model

`GET ${GUAARDVARK_URL:-http://localhost:5000}/api/batch-video/models` lists the registry with `is_downloaded` / `is_ready` (and `missing_files`), `capabilities` (`modes` t2v/i2v, `max_frames`, `native_fps`, `aspect_ratios`, `min_steps`, `speed_profiles`, `audio_out`), `vram_mb`, `size_gb`, `license`. Installed on a typical box:

| id | what it is | notes |
|---|---|---|
| `wan22-5b` | Wan 2.2 TI2V-5B, t2v + i2v, 24 fps, up to 121 frames | the everyday default |
| `wan22-14b` / `wan22-14b-i2v` | Wan 2.2 14B MoE, 16 fps, 81 frames | best quality; `speed_profile: lightx2v-4` for 4-step Lightning |
| `ltx23-distilled-fp8` | LTX-2.3 distilled, 8 steps, 161 frames | fastest long clips |
| `minimax-h3-int8` | MiniMax H3, text / first / last / first+last frame, **generates its own stereo soundtrack and spoken lines** | pass `audio: true`; ~6.5 min for 5 s on a 16 GB card |
| `cogvideox-5b` / `-i2v` | CogVideoX, 8 fps, 49 frames | legacy |

The active default is `GET /api/settings/active_video_model` (`resolved.t2v`, `resolved.i2v`, `resolved.scene`). Never pass a step count below the model's `min_steps`; the server raises it and the result would be smeared anyway.

## One clip: MCP `generate_video`

- `prompt`: scene, subject, motion, style, and any spoken lines (H3 speaks them).
- `model`, `duration_s` (clamped to the model), `aspect_ratio` (one the model declares), `style` (cinematic, realistic, anime, 3d_animation, ...), `num_inference_steps`, `speed_profile`.
- `loras` (ids or names from Manage Video Models, optional `:strength`) and `text_encoder`: the user's own, for the model that renders; see the models skill.
- `audio: true` forces a soundtrack-capable model (H3) and fails on a silent family.
- `first_image` / `last_image`: document id or path; last frame needs a first+last mode model.
- `reference_images` (up to 9), `reference_clips` (up to 3, 2-15 s, their own sound left out) and `reference_audio` (up to 3): lock a person, look, motion or voice on the reference build (`minimax-h3-ref2va-int8`, picked when no model is named). The prompt names them `<Picture N>`, `<Video N>`, `<Audio N>`; to keep a clip's sound, pass its track as `reference_audio`. In the Studio this is the References input on Video Gen.
- `wait_for_result` default false: the tool returns a batch id and a Studio deep link at once. Give the user the link; poll `get_generation_status(batch_id=...)` (MCP) or `GET /api/batch-video/status/<batch_id>` if they ask you to wait. `wait_for_result: true` blocks for the clip, up to 30 minutes. `cancel_generation(batch_id=...)` stops a queued or running batch when the user asks; the clip in progress is interrupted.

## Looping animation: MCP `generate_animation`

Frame-morph GIF/MP4 via img2img: `prompt`, `motion`, `frames` 2-24, `strength` 0.1-0.5, `format` gif|mp4|both. Use for short loops and stickers, not for cinema clips. Over MCP it answers at once with a job id (`tooljob_...`); poll `get_generation_status` for the GIF and MP4 URLs, or pass `wait_for_result: true` to wait up to 60 s for them.

## Batch: REST

```bash
B=${GUAARDVARK_URL:-http://localhost:5000}
# text to video, one clip per prompt
curl -s -X POST $B/api/batch-video/generate/text -H 'Content-Type: application/json' -d '{
  "prompts": ["a red kite over a grey sea", "the same kite at dusk"],
  "model": "wan22-5b", "aspect_ratio": "9:16", "prompt_style": "cinematic", "enhance_prompt": true, "seed": 42
}'
# image to video
curl -s -X POST $B/api/batch-video/generate/image -H 'Content-Type: application/json' -d '{
  "image_paths": ["/abs/path/frame.png"], "prompt": "slow push in, wind in the grass", "model": "wan22-5b"
}'
```
Frame shape: `aspect_ratio` (one the model declares, e.g. `16:9`, `9:16`, `1:1`) gives the model's own canvas in that shape; `width` + `height` set it exactly and win over it. With neither, the clip is the model's default 16:9 frame. Keys the server does not know are ignored, so spell them as written here. Optional keys the server honours: `negative_prompt`, `guidance_scale`, `motion_strength`, `interpolation_multiplier` (RIFE frame interpolation), `combine_frames`, `lora_name` + `lora_strength`, `adapters`, `guides` (per-prompt audio/image anchors on models that declare them), `last_frame_paths` (image route), `storyboard_concept` / `storyboard_shots`. Leave `lora_strength` out to use the LoRA's catalog strength; send a number to override it. Poll `GET $B/api/batch-video/status/<batch_id>`; files via `GET $B/api/batch-video/video/<batch_id>/<video_name>`; cancel `POST $B/api/batch-video/batch/<batch_id>/cancel`; retry `POST $B/api/batch-video/retry/<batch_id>`.

## A talking or singing shot: lip sync (REST)

A picture of a face plus a voice clip becomes a clip whose mouth follows the voice. It renders on the talking model (`wan22-s2v-14b`), which must be installed; the clip's size, length and steps are that model's own, so the usual clip settings are left out.

```bash
curl -s -X POST $B/api/batch-video/generate/image -H 'Content-Type: application/json' -d '{"image_paths": ["/abs/path/face.png"], "prompt": "she speaks to the camera, slight nod", "lip_sync": true, "lip_sync_check": true, "guides": [[{"kind": "audio", "path": "/abs/path/line.wav"}]]}'
```

`guides` holds one list per picture, and each needs one `{"kind": "audio", "path": ...}`: a library document, a served URL, or a file in the install, uploads or outputs folders. A request without a voice, with a file that is not audio, or with a voice longer than one clip covers is refused with a sentence that says which; relay it. Make the voice first with the `voice` skill when the user has only the words.

Every lip-sync clip is scored. In the batch status, each result's `metadata.lip_sync` carries `state`: `in_sync`, `correctable` (off by a fraction of a second that the spare footage absorbs), `offset` (off by more than that), `low`, `no_face` (no face in most frames) or `not_scored` with a `reason`. `"lip_sync_check": true` renders again, up to three tries, when a take comes back out of step, so it can take three times as long: say so. Report the state as it came back; do not call an `offset` clip in sync.

## Not a single clip

- One unbroken camera move longer than a clip, or two clips joined by new footage: the `long-take` skill.
- A narrated explainer with title cards and charts: the `explainer` skill (no video model, CPU only).
- A GIF from a clip that exists: `make_gif` in the `video-editor` skill.
- A clip rendered overnight or at a set time: the `schedule` skill.

## Rules

- Quote the model and the queued batch id back to the user. Never claim a clip is done until the status route says so.
- The GPU is exclusive: while video renders, chat models are evicted. Warn before queuing a long batch.
- The Studio page (Video Gen) shows the same queue; the user may prefer to watch it there.
