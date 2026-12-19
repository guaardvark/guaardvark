---
name: long-take
description: >-
  Make one unbroken camera move of 5 to 60 seconds (a slow push-in, pull-back, pan, crane, track or follow) on the user's GPU through Guaardvark, or connect two videos the user already has with about five seconds of new footage and join them. Use when the user asks for a long continuous shot, a one-take opening, a shot longer than a single clip, a transition shot between two clips, two videos joined smoothly, or a gap in a shot filled.
---

# Long takes and clip bridges with Guaardvark

Read `setup` first. Both run on `wan22-14b-i2v` through the `comfyui` plugin, and a long take paints its keyframes with an image model (`moss-image` unless the take says otherwise). Check both are ready (`GET /api/batch-video/models`, `GET /api/batch-image/models`) before promising anything. These renders hold the GPU far longer than a clip: a 30-second take takes about an hour on a 16 GB card.

For a clip of a few seconds use the `video` skill. For a film from a script use `film-crew`.

## A long take: MCP `generate_long_take`

- `brief`: what the shot shows from its first frame to its last, in the user's words.
- `seconds`: 5 to 60 in steps of 5, default 30.
- `shape`: `16:9` (default), `9:16` or `1:1`. `size` for 16:9: `full` (1280x736, the default), `draft` (832x480, about three times faster) or `quick` (640x352, about six times faster). 9:16 and 1:1 are offered at draft size only: leave `size` out for them.
- `speed`: `lightning` (4 steps, the default) or `standard` (25 steps, about five times longer).
- `look`: light, palette, art style. `opens_on` / `ends_on`: a picture from the user's library (document id or filename) the take starts or finishes on. A push-in is built backward from the picture it ends on.
- `loras`, `image_loras`, `text_encoder`: LoRAs and an encoder the user added in Manage Video Models or Manage Image Models, by id or name, comma-separated, each optionally `:strength`. One that is not installed or not made for the model is refused.
- `review` defaults to true: a local chat model plans the camera move and a keyframe every 5 seconds, then the take stops for the user. Pass `review: false` only when the user said to just make it.

The call returns a take id (`ls_...`) at once. Everything after goes through `long_take_step(take_id=..., action=...)`:

| action | what it does |
|---|---|
| `status` (default) | where the take stands, the plan (camera move, motion, each keyframe with its time and state), the expected render time, how many render versions are saved, and the video link once rendered |
| `keyframes` | makes the keyframe pictures still needed (GPU, about half a minute each). It does not repaint a keyframe that already has a picture |
| `render` | renders the take. Only after the user has agreed to the plan |
| `replan` | writes a whole new plan from the brief; every keyframe changes |
| `stop` | stops the stage that is running |

Run it in this order: start, read the plan back to the user from `status`, `keyframes`, show the keyframes, state the render time `status` reports, `render` on a clear yes, then poll `status` every minute or so.

The status is text. To show the keyframe pictures, give the user the take's page, `/long-take?take=<take id>` in the Studio, or read `plan.keyframes[].url` from `GET /api/long-shot/<take id>`.

When the user wants something to look at soon, keep `review` true and make the take small: `size: "quick"` or `"draft"` for 16:9 (9:16 and 1:1 are already draft). The take can be rendered again at full size from the same keyframes.

One wrong keyframe has no MCP action; `replan` is for a wrong move, not a wrong picture. Change that keyframe over REST (below) and then `long_take_step(action="keyframes")` paints only the one sent back, or send the user to the Studio's Long Take page, which edits, replaces, reorders, inserts and deletes single keyframes.

## A bridge between two clips: MCP `bridge_clips`

- `clip_a` (the bridge leaves from its end) and `clip_b` (the bridge arrives at its start): library document ids or file names.
- `prompt`: what happens between them. Left out, the two moments are described for the model, which usually fades one into the other. A plain sentence saying who moves where and what the camera does gives a real shot.
- `action: "write"` with `clip_a`, `clip_b` and a plain sentence in `prompt` returns a prompt written from that sentence and the two end pictures, and renders nothing. Show it, then start the bridge with it.
- `size`: `quick`, `draft` or `full`; left out, the smallest size offered for clip A's shape.
- `loras` and `text_encoder`: the user's own from Manage Video Models, as for a long take.

The bridge takes clip A's shape and frame rate. It renders on the GPU for minutes: state that before starting (`GET /api/clip-bridge/probe?clip=<id or file name>` gives the estimate in seconds for each size on this machine). The call returns a bridge id at once; call again with `bridge_id` to read progress and get two videos, the bridge alone and the three joined. The joined video keeps both clips' sound, with silence over the bridge. `action: "stop"` with `bridge_id` stops the render.

## Without MCP: REST

`B=${GUAARDVARK_URL:-http://localhost:5000}`.

```bash
curl -s -X POST $B/api/long-shot -H 'Content-Type: application/json' -d '{"brief": "A slow push-in across a workbench to a pocket watch being repaired", "duration_s": 30, "style": "warm lamp light", "settings": {"size": "draft"}}'
```

REST names differ from the tool: `duration_s` is the tool's `seconds`, `style` its `look`, `start_image` / `end_image` its `opens_on` / `ends_on` (a library document id or filename), and shape, size and speed go in `settings` (`"aspect_ratio": "9:16"`, `"size": "draft"`). The take plans and stops; `"run_through": true` carries on through keyframes and render. `GET $B/api/long-shot/<id>` is the status (`plan`, `estimate`, `heartbeat`, `final_url`). `POST $B/api/long-shot/<id>/keyframes`, `/segments` (the render), `/replan` and `/stop` move it on. The render can be saved for later instead: `POST $B/api/night-shift/jobs {"type": "long_take", "path": {"take_id": "<id>"}, "request": {}}`, with `"when"` as the schedule skill gives it. To change one keyframe while no stage is running: `PATCH $B/api/long-shot/<id>/plan {"keyframes": [{"index": 2, "frame": "what this keyframe should show"}]}` (indices count from 0; `"image": <document id or filename>` supplies a picture instead). The changed keyframe goes back to pending with the stretches on both sides of it, and the next `/keyframes` paints it; `POST $B/api/long-shot/<id>/keyframes {"only": [2]}` repaints chosen ones. A take keeps its edits and its finished renders. `POST $B/api/long-shot/<id>/history {"action": "undo"}` (or `"redo"`) steps through plan edits; the status says whether either is possible (`can_undo`, `can_redo`) and lists every completed render under `versions` (id, number, size, seed, url, `current`). `{"action": "restore", "version": "<id>"}` brings a version back with its plan, keyframes and settings; `{"action": "delete", "version": "<id>"}` removes that version's video files for good, so only on the user's word. `POST $B/api/long-shot/<id>/fork` makes a separate draft and renders nothing: `{"mode": "range", "start": 1, "end": 3}` copies those keyframes (indices from 0, pictures already made) into a new take, and `{"mode": "continue", "brief": "what happens next", "duration_s": 10}` starts a new take from the last frame of the current render. A continuation is its own take: it is not joined to the first and may not keep the camera's speed.

`GET $B/api/long-shot` lists takes with the lengths, shapes and sizes this machine offers (`limits`, `canvases`) and whether the Lightning speed is installed (`lightning_installed`).

```bash
curl -s -X POST $B/api/clip-bridge -H 'Content-Type: application/json' -d '{"clip_a": 812, "clip_b": 813, "prompt": "She walks out of the doorway and the camera follows her into the street"}'
```

`clip_a` and `clip_b` take a library document id or a file name, as the tool does. Optional `size`, `seed`, and `a_end` / `b_start` (seconds into each clip where the bridge leaves and arrives; REST only). `GET $B/api/clip-bridge/<id>` reads it (`status`, `heartbeat`, `bridge_url`, `joined_url`); `POST $B/api/clip-bridge/<id>/stop` stops it; `POST $B/api/clip-bridge/write` with the same clips and `prompt` is the prompt writer. `GET $B/api/clip-bridge/probe?clip=<id>` gives a clip's shape and the sizes a bridge from it is offered at.

## Rules

- Say the expected time before any `render`, from the status, not from memory. The GPU is exclusive for all of it and the chat model is unloaded meanwhile.
- A take the user has not agreed to is not rendered. Planning and keyframes are cheap; the render is not.
- Keyframes decide the take. When one is wrong, it is fixed before rendering, not rendered and hoped for.
- Over MCP a clip or picture named by document id is read only when its file sits in Guaardvark's uploads folder or an outputs folder MCP serves. A refusal says so; relay it and offer the Studio page.
- Never overwrite the user's clips: a bridge writes new files and leaves both sources alone.
- A long take's render can wait for the night shift once the user has agreed to the plan and every keyframe has its picture: `schedule_job` with `tool: "long_take_step"` and `arguments: {"take_id": "...", "action": "render"}` (or `when: "at"` with a time). The job ends when the take is rendered, fails or is stopped. Planning, keyframes and bridges are not scheduled; start them when the user is ready for the GPU to be busy.
