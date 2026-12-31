---
name: music
description: >-
  Generate full songs with vocals or instrumentals (ACE-Step) and sound effects or ambience (Stable Audio Open) on the user's GPU through Guaardvark's Audio Foundry. Use when the user asks for a song, lyrics or a song written from an idea, a beat, a jingle, background music, a cover of their own recording, a song re-sung in their saved voice, or a sound effect, made locally with no subscription.
---

# Music and sound effects with Guaardvark

Read `setup` first; needs the `audio_foundry` plugin. `B=${GUAARDVARK_URL:-http://localhost:5000}`. ACE-Step takes ~10 GB VRAM; the orchestrator evicts other models while it runs.

## A song

Over MCP, call `generate_music` (`style`, optional `lyrics`, `seconds` up to 240, `instrumental`, `seed`, `model`); it returns a `job_id` for `get_generation_status`, which reports the file and a download link when the song is done. Without MCP, use REST:

```bash
curl -s -X POST $B/api/audio-foundry/generate/music -H 'Content-Type: application/json' -d '{
  "style_prompt": "indie folk, fingerpicked acoustic guitar, warm male vocal, 96 bpm, intimate",
  "lyrics": "[verse]\nLines here\n[chorus]\nHook here",
  "negative_prompt": "distorted, muddy, synth",
  "duration_s": 90, "instrumental_only": false,
  "output_format": "wav", "seed": 1234, "async": true
}'
```
- `model`: omit to use the installed model, ACE-Step 1.5 ahead of v1; `"ace-step"` for ACE-Step v1; `"ace-step-1.5"` for ACE-Step 1.5 (MIT, 48 kHz, turbo model plus a planner) once it is installed in Audio Studio → Manage models. A named model that is not installed → `400` with `needs_install`; nothing is downloaded.
- For v1, `style_prompt` uses ACE-Step's tag vocabulary: genre, instruments, mood, tempo, vocal type. Vague words ("professional", "futuristic") drift to the model's prior; be concrete. `POST $B/api/audio-foundry/rewrite-music-prompt` turns plain English into that tag form. For 1.5, write a sentence. The loaded 1.7B planner expands it into a caption, lyrics, tempo, key and meter before the render, and keeps a bpm or key written in the sentence. `POST $B/api/audio-foundry/plan-music` with the same body as generate returns that arrangement and does not render. `negative_prompt` is accepted but neither ACE-Step model applies it (the result says `negative_prompt_applied: false`).
- `lyrics` with `[verse]` / `[chorus]` / `[bridge]` markers; omit or set `instrumental_only: true`.
- `duration_s` up to 240. Always send `"async": true` for anything over a few seconds.
- Response `202 {"job_id"}` → poll `GET $B/api/audio-foundry/jobs/<job_id>`; done when `status` is `done`, with `path`, `document_id`, `duration_s`, `seed`. Reuse the seed to reproduce a take.

## Words and arrangement before any audio

None of these render audio.

- `POST $B/api/audio-foundry/write-song {"description": "a slow song about leaving a small town", "structure": ["verse", "chorus", "verse", "chorus", "bridge", "chorus"], "language": "en", "instrumental": false}` has the local chat model write a `title`, a `style` caption and `lyrics`. `"mode": "rewrite"` with `style` and `lyrics` reworks what the user already has. `fallback: true` with a `reason` means the chat model did not answer and the text is a stand-in: say so.
- `POST $B/api/audio-foundry/polish-song {"style": "...", "lyrics": "...", "instrumental": false}` returns tempo, key, meter, language and length for ACE-Step 1.5 and leaves the words as typed. When the style names something (a song, a film, an artist, an occasion) or asks for something, `caption` holds the sound it means: show it to the user and send it as `style_prompt`, with what they typed as `title`. An empty `caption` means the style goes as typed; `fallback: true` means the chat model did not answer and nothing was read from the style. Values the user already gave (`bpm`, `keyscale`, `timesignature`, `vocal_language`, `duration_s`) are kept.
- `POST $B/api/audio-foundry/plan-music` is ACE-Step 1.5's own planner (above); `rewrite-music-prompt` is the tag writer for v1.

Show the words to the user before generating. They are the user's song, and a render is minutes.

## Cover a recording (ACE-Step 1.5)

Send the generate request with `"model": "ace-step-1.5"`, `"cover_document_id": <library document id of the recording>` and the new sound in `style_prompt`; `"cover_strength"` (0 to 1) is how closely it follows the recording. The cover runs at the recording's length. Only a recording in the user's library is read: a path of your own is ignored, and any other model answers 400. Ask whose recording it is before covering someone else's song.

## Sing it in my voice (experimental, off by default)

Re-sings a library song's vocal in one of the user's saved voices. `GET $B/api/audio-foundry/sing/setting` says whether it is `enabled` and whether the separator model is `installed`. While it is off the start route answers 403 `feature_disabled`: tell the user it is switched on in Settings → Voice, and do not switch it on yourself.

```bash
curl -s -X POST $B/api/audio-foundry/sing -H 'Content-Type: application/json' -d '{"document_id": 77, "voice_id": "clone:my-voice.wav", "keep_melody": true}'
```

It answers 202 with a job id for the usual job polling. `voice_id` must be a saved voice with a consent record (403 `needs_consent` otherwise), and a missing separator answers 400 `needs_install` naming the model; nothing downloads on its own.

## How a song was made, and making it again

`GET $B/api/media/recipe/<document_id>` returns the recipe of a library file: the settings it was made with. `GET $B/api/media/audio?limit=60` lists the audio library. `POST $B/api/media/regenerate {"document_id": 77, "same_seed": true}` queues the same request again; `same_seed: false` gives a new take. Use the recipe to answer "what prompt made this" instead of guessing.

## A sound effect or ambience

```bash
curl -s -X POST $B/api/audio-foundry/generate/fx -H 'Content-Type: application/json' -d '{
  "prompt": "rain on a tin roof, distant thunder, no music", "duration_s": 20, "output_format": "wav", "async": true
}'
```
`duration_s` up to 47. Same job polling.

## Then

- To have a song made overnight, use the `schedule` skill (`feature: "music"`, which makes an instrumental).
- A finished song can go straight into the `music-video` skill as the `song`.
- Jobs: `GET $B/api/audio-foundry/jobs` lists, `DELETE` clears finished ones.
- Attribution comes back in the job result; keep it with the file if the user publishes.
