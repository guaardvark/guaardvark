---
name: models
description: >-
  Add any Hugging Face image or video model, checkpoint or LoRA to Guaardvark from a URL, list what is installed, download registry models on request, and install, switch or remove audio and chat (Ollama) models. Use when the user pastes a huggingface.co link or a .safetensors URL, asks whether it can run a given model, wants a new LoRA or checkpoint available in the Studio, or asks to install or switch a voice, music or chat model.
---

# Models and LoRAs with Guaardvark

`B=${GUAARDVARK_URL:-http://localhost:5000}`. Nothing downloads without an explicit Install; the product never phones home on its own. Always confirm the size and the license with the user first.

## What is there

- Video: `GET $B/api/batch-video/models` (registry + user catalog, with `is_downloaded` / `is_ready`, `missing_files`, `capabilities`).
- Image: `GET $B/api/batch-image/models` (rows under `data.models`; no `is_ready` field: a row is usable when `availability` is `"ready"`, otherwise `downloadable`, `needs_licence`, `needs_token`, `unreachable` or `no_engine`, with `missing_files`).
- Download a registry model: `POST $B/api/batch-video/models/download {"model_id": "wan22-14b"}` / `POST $B/api/batch-image/models/download {"model_path": "<id>"}`; progress at `GET .../models/download-status`.
- Chat photo-tool packs install from **Manage Image Models → Image editing**: `qwen-image-edit` (~28 GB with its encoder and VAE), `flux-kontext-dev`, `pulid-flux` (with its face files, EVA02-CLIP and `flux-dev`), `bgremove-birefnet` / `bgremove-u2net`. The rows come back as `editing` in `GET $B/api/batch-image/models`; Install with `POST $B/api/batch-image/models/download {"model_path": "comfy:<pack id>"}`. Confirm size and license; never start those downloads unless the user asked.

## Audio models

`GET $B/api/audio-foundry/models` lists the voice, music and sound-effect models (`id`, `installed`, `size_gb`, `license`, `missing_files`, and `optional` packs such as `chatterbox-multilingual`, `chatterbox-turbo`, `ace-step-1.5`, `stable-audio-open`). Install one with `POST $B/api/audio-foundry/models/download {"id": "<id>"}` and follow `GET $B/api/audio-foundry/models/download-status`. Before removing one, `GET $B/api/audio-foundry/models/<id>/removal` shows what would be deleted and whether it is busy; `DELETE $B/api/audio-foundry/models/<id>` removes it.

## Chat models (Ollama)

- `GET $B/api/ollama-models` lists the catalog with install state and whether each fits this machine, plus other installed models. `GET $B/api/model/list` lists what chat can use now, and `POST $B/api/model/set {"model": "<name>"}` switches the active chat model (it reloads in the background; chat is slow until it finishes).
- `POST $B/api/ollama-models/pull {"model": "<name>"}` starts a pull through the local Ollama; `GET $B/api/ollama-models/pull-status` follows it. `POST $B/api/ollama-models/delete {"model": "<name>"}` deletes one; the active chat and embedding models are refused.
- `POST $B/api/ollama-models/search {"q": "..."}`, `/lookup` and `/check-updates` ask ollama.com, only when the user asked to search or check, and answer 409 while Network Access is off.

Switching the chat model, pulling and deleting all change the user's machine: state the size and get a yes first, the same as for image and video models.

## Add from a Hugging Face URL (the "paste a link" path)

1. Inspect: `POST $B/api/batch-video/models/from-hf {"url": "https://huggingface.co/<org>/<repo>"}` (or the `batch-image` twin). The server reads the repo and returns what it found: files, revision, the likely `role` (checkpoint, LoRA, VAE, text encoder), `family`, whether a `model_index` exists, and a proposed catalog entry.
2. Show that to the user: which file(s), role, family, size, license.
3. Register (and optionally install) with `POST $B/api/batch-video/models/user` (or `batch-image`) sending the entry back. Send `"install": true` to start the download (only once the user has said yes to the size and license) or `"install": false` to register it without downloading; always send the flag. `role` and `family` (image) or `like` (video) decide where the Studio offers it. The server re-inspects the repo; do not send `has_model_index` from the client. Gated repos need `HF_TOKEN`; confirm size and license from the Look-up response first.
4. Remove: `DELETE .../models/user/<model_id>` with `{"delete_files": true|false}`.

## Using a user LoRA

- Batch image: `adapters: [{"id": "<user model id>", "strength": 0.8}]` on `/generate/prompts` (`scale` is read as the same thing; `strength` wins if both are sent). Leave the strength out to use the LoRA's default, 0.8.
- Batch video: `lora_name` + `lora_strength`, or `adapters: [{"id": "<user model id>", "strength": 0.7}]` on `/generate/text` (`scale` is read the same way as for images). Leave the strength out to use the LoRA's own strength from its catalog entry (0.7 for LoRAs added in Manage Video Models); send a number to override it.
- MCP tools: `generate_image`, `edit_image`, `inpaint_image`, `outpaint_image`, `generate_video` and `bridge_clips` take `loras`, a comma-separated list of LoRA ids or names, each optionally followed by `:strength` (`"user-zimage-ink-wash:0.7"`). `generate_video` and `bridge_clips` also take `text_encoder`. A LoRA that is not installed, or was made for another model than the one that renders, is refused with a sentence to relay. An edit takes the LoRAs of its editing model: Qwen-Image-Edit LoRAs on Qwen-Image-Edit (LoRAs trained on Qwen-Image 1.0 are added as these), FLUX.1 LoRAs on Kontext, MOSS-Image LoRAs on MOSS-Image Edit.
- CLI: `guaardvark images generate --lora <id>[:strength]`, `guaardvark videos generate --lora ... --text-encoder ...`, `guaardvark bridge make --lora ...`; repeat `--lora` for more.
- Trigger words: each LoRA row in `GET $B/api/batch-image/models` (`adapters`) and the image Look-up response carry `trigger_words`, the ones its card (`instance_prompt`) or file header declares; often empty. The REST routes add nothing to a prompt: tell the user what they are, and put one in the prompt only when the user asks. `generate_image` with `loras` puts the words the prompt lacks in front of it and returns the prompt it used.
- A trained Cast LoRA is different: it rides on `subject_ids` (the cast skill).

## Rules

- A direct `.safetensors` URL works when it lives on huggingface.co; the inspector needs the repo to read the file list. For other hosts, ask the user to download the file and drop it in the Studio's model folder instead.
- Declared limits (min steps, max frames) come from the registry entry; a user model inherits them from `like`/`family`. Do not invent numbers for a model the registry does not know.
