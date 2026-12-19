---
name: voice
description: >-
  Narration and text-to-speech on the user's machine through Guaardvark's Audio Foundry (Chatterbox, Kokoro, Piper) and consent-gated voice cloning from a reference clip. Use when the user wants a voiceover, narration of a script, a spoken line, "make it sound like this voice", or a recording transcribed to text.
---

# Voice with Guaardvark

Read `setup` first. Expressive voices need the `audio_foundry` plugin running; Piper works without it. `B=${GUAARDVARK_URL:-http://localhost:5000}`.

## Which engine

| engine | route | when |
|---|---|---|
| Chatterbox | Audio Foundry `backend: "chatterbox"` | expressive, emotion presets, **cloning** |
| Kokoro | Audio Foundry `backend: "kokoro"` | fast, clean, 53 built-in voices in 9 languages (`af_heart` default); runs on the CPU without a GPU |
| Piper | `/api/voice/text-to-speech` | offline fallback, no GPU |

`GET $B/api/audio-foundry/voices` lists what is installed. `GET $B/api/voice/voices` lists Piper voices.

## Speak a line or a script

Over MCP, call `generate_speech` (`text` up to 3000 characters, optional `voice` such as `af_heart`, `engine` auto | kokoro | chatterbox, and for Chatterbox `emotion`, `exaggeration`, `cfg_weight`, `temperature`, `seed` and `chatterbox_model` english | multilingual | turbo); it waits and returns the file with a download link. Cloning is not offered over MCP. The CLI has the same options: `guaardvark audio tts "..." --emotion sad --seed 7`. Without MCP, use REST:

```bash
curl -s -X POST $B/api/audio-foundry/generate/voice -H 'Content-Type: application/json' -d '{
  "text": "The line to speak.",
  "backend": "auto",            # auto | chatterbox | kokoro
  "voice_id": "af_heart",       # Kokoro voice, or omit
  "emotion": "calm",            # Chatterbox preset, or omit
  "exaggeration": 0.5, "cfg_weight": 0.5, "temperature": 0.8,   # Chatterbox knobs, optional
  "seed": 7, "output_format": "wav", "async": true,
  "chatterbox_model": "turbo"   # optional install: performs [laugh], [sigh] and other reactions
}'
```
- Short text returns the file directly (`path`, `document_id`). With `"async": true` or long text you get `202 {"job_id"}`: poll `GET $B/api/audio-foundry/jobs/<job_id>` until `status` is `done`; the result has `path` and `document_id`. Cancel: `POST .../jobs/<job_id>/cancel`.
- Multi-section narration with pauses: `POST $B/api/voice/narrate` `{"script": "...", "engine": "kokoro", "voice": "...", "pause_between_sections": 0.6, "output_format": "wav"}`.
- Piper only: `POST $B/api/voice/text-to-speech {"text", "voice": "libritts"}` returns `audio_url`.

## Script markup

The text may carry tags; they are never spoken. Full list: `docs/VOICE_MARKUP_GUIDE.md`.

- `[pause 1.5s]`, `[pause 500ms]`: exact silence (0.05 to 30 s). A blank line adds a 0.45 s breath. All engines.
- `[angry]...[/angry]`, also `calm`, `sad`, `warm`, `happy`, `emphatic`, `dramatic`, `yell`, `flat`, `narration`, `neutral`: reads the wrapped words with that preset, then returns to the request's `emotion`. `[tone: sad]` holds until `[tone: reset]`. `[intensity 1.3]...[/intensity]`, `[pace 0.3]...[/pace]`, `[temperature 0.6]...[/temperature]` set one knob for a passage. Chatterbox Standard and Multilingual only.
- `[laugh]`, `[chuckle]`, `[sigh]`, `[gasp]`, `[cough]`, `[sniff]`, `[clear throat]`, `[groan]`, `[shush]`: performed by Chatterbox Turbo (English, cloning needs a clip over 5 s). Other engines leave them out of the read.
- Other bracketed text (`[sic]`, `[1]`) is read as written; `\[pause 1s]` reads a tag as words.

## Clone a voice (consent-gated)

1. The reference must go through the upload route; that is what records consent. Arbitrary file paths are refused with 403.
   ```bash
   curl -s -X POST $B/api/audio-foundry/voice-clips/upload -F file=@/abs/path/ref.wav -F name="Narrator sample"
   ```
   The response gives the stored path. `GET $B/api/audio-foundry/voice-clips` lists clips.
2. Generate with `"backend": "chatterbox", "reference_clip_path": "<that path>"`.
3. Before uploading, ask whether the voice belongs to the user or someone who consented. Do not clone a public figure or anyone who has not agreed. Refuse politely if unclear.

## Saved voices, languages and the system voice

- A saved voice is a clip the user recorded or imported and confirmed consent for. `GET $B/api/audio-foundry/voices` lists them under `saved`; each is named `clone:<clip file>` and passed as `voice` (MCP) or `voice_id` (REST). `PATCH $B/api/audio-foundry/voice-clips/<clip_id> {"name": "..."}` renames one without changing its id.
- Languages: Chatterbox Multilingual speaks 23 (`chatterbox.multilingual.languages` in the same answer, each with a `code` and whether it is `available`); Kokoro's voices cover 9, and a Kokoro voice reads in its own language. Over REST, `"language": "de"` with no voice needs Chatterbox Multilingual installed, and some languages need their pack as well; a refusal names what to install. Write the text in the language to be spoken.
- A default voice per language: `POST $B/api/audio-foundry/voice-clips/<clip_id>/language-default {"language": "de", "default": true}`. A request that names that language and no voice is then spoken in it. A language has one default, so this takes it from the voice that had it.
- The system voice is what speaks when a caller names none: `GET $B/api/audio-foundry/system-voice`, and `POST` with `{"voice": "<id>"}` to set it (an empty id clears it). These two are the user's settings: change them when asked, not to make one request work.

## Speech to text, and voice chat

- Transcribe a recording on this machine: `curl -s -X POST $B/api/voice/speech-to-text -F audio=@/abs/path/recording.wav`. The answer carries the words in `text`; a recording with no speech answers 400 "No speech detected in audio". It is rate-limited, since the Studio's voice chat sends one request per utterance: transcribe files one after another, not in parallel.
- `GET $B/api/voice/speech-model` shows the speech recognition model in use and the installed ones it can be set to; `POST` with `{"model": "<id>"}` chooses one. Only an installed model is accepted and nothing downloads.
- Voice chat in the Studio is the user talking to Guaardvark with a microphone; an agent does not hold that conversation. To talk to Guaardvark as text, use the `chat` skill. For a team of assistants the user speaks to hands-free, use the `voice-team` skill.

## Rules

- 10 to 20 seconds of clean speech is enough for a clone; more is not better.
- Say which engine ran (the response reports it); `auto` falls back to Kokoro on a Chatterbox error.
- Audio files are local under `data/outputs/`; they also appear in the Audio library page.
