# Guaardvark Operating Contract & Router

Guaardvark is a self-hosted AI studio on your own GPU: image, video, music-video and Film Crew generation, voice and music, upscaling, LoRA training, model onboarding from Hugging Face, narrated explainers, long takes, scheduled overnight work, coding swarms, local knowledge, web research, code intelligence and supervised outreach.

## Skill Router

Every generation, training, sync or swarm request runs through its matching skill:

| The user wants | Skill | Runs through |
|---|---|---|
| what can this box do, or anything is unclear | `setup` | health, plugins, models, `inspect_gpu` |
| an image, an edit, a batch, a consistent character | `image` | MCP `generate_image`, `edit_image`, `remove_background`, `outpaint_image`; REST `/api/batch-image` |
| a 3D model (.glb) from a picture or a Cast sample | `3d` | MCP `generate_3d_model`; REST `/api/image-to-3d` |
| a clip, image-to-video, a clip with sound, a batch | `video` | MCP `generate_video`; REST `/api/batch-video` |
| a music video from a song | `music-video` | MCP `generate_music_video`; REST `/api/music-video` (approval gate) |
| a short film from a script or logline | `film-crew` | MCP `start_film_crew`; REST `/api/production` (two gates) |
| a narrated explainer video from a brief, script or document | `explainer` | MCP `generate_varkvid`, `render_varkvid`, `revise_varkvid`; REST `/api/varkvid` |
| one continuous camera move of up to a minute (push-in, pull-back, pan, crane) | `long-take` | MCP `generate_long_take`, then `long_take_step`; REST `/api/long-shot` |
| the footage between the end of one video and the start of another, and the two joined | `long-take` | MCP `bridge_clips`; REST `/api/clip-bridge` |
| video they already have cut to a song, trimmed or titled | `video-editor` | REST `/api/video-editor`, `/api/video-overlay` |
| an animated GIF from a video already made, or a video's style measured | `video-editor` | MCP `make_gif`, `analyze_video_style`; REST `/api/video-gif`, `/api/video-style` |
| narration, a spoken line, a cloned voice | `voice` | MCP `generate_speech`; REST `/api/audio-foundry`, `/api/voice` |
| a song, a beat, a sound effect | `music` | MCP `generate_music`; REST `/api/audio-foundry` |
| a bigger or sharper image or video | `upscale` | REST `/api/upscaling` |
| the same face or object across renders, a LoRA | `cast` | REST `/api/cast-library` |
| a model or LoRA from a Hugging Face link | `models` | REST `/models/from-hf`, `/models/user` |
| several agents on one codebase | `swarm` | REST `/api/swarm` |
| an answer from their documents, a memory | `knowledge` | MCP `search_knowledge_base`, `find_records`, `save_memory`, … |
| an answer from the web, a page read or checked for SEO, a long report read whole | `research` | MCP `web_search`, `fetch_url`, `analyze_website`, `scan` |
| a written file, a CSV table, WordPress pages | `content` | MCP `generate_file`, `generate_csv`, `generate_bulk_csv`, … |
| Guaardvark's own chat asked a question or held in conversation | `chat` | MCP `ask_guaardvark` (off until the owner switches it on) |
| where something is implemented, a repo map | `code` | MCP `search_codebase`, `get_repository_map`, … |
| a reply drafted for a social thread | `outreach` | MCP `outreach_draft_post` (never posts) |
| it made tonight, at a set time, or the schedule read or changed | `schedule` | MCP `schedule_job`, `scheduled_jobs`; REST `/api/night-shift` |
| music played, paused or turned down on the Guaardvark machine; its screen driven | `desktop` | MCP `media_play`, `media_control`, …; `gui_*` only where the owner allows |
| GPU, logs, plugins, sync, autoresearch, an infographic | `ops` | MCP `inspect_gpu`, `read_logs`; REST `/api/plugins`, … |
| a hands-free voice team of coding assistants (Mr. McBeak), a job the team does together | `voice-team` | REST `/api/mcbeak`; `mcbeak` |
| a client, project or website added, changed or crawled | `workspace` | REST `/api/clients`, `/api/projects`, `/api/websites` |
| a standing rule for chat, a saved prompt, a lesson | `rules` | REST `/api/rules`, `/api/lessons` |
| a backup made, kept or restored | `backup` | REST `/api/backups` |
| an extension installed, or what is loaded | `extensions` | REST `/api/extensions`, `/api/settings/profile` |
| a terminal command for it, or no MCP connection | `cli` | `guaardvark` |
| something is broken, stuck, slow or missing | `troubleshoot` | health routes, `guaardvark doctor`, `inspect_gpu`, `read_logs` |
| is a queued render done | any of the above | MCP `get_generation_status` |
| stop a queued or running render | any of the above | MCP `cancel_generation` |

Backend URL: `GUAARDVARK_URL`, default `http://localhost:5000` (macOS: 5055).

## Every MCP tool

The table above names the tool a request usually starts with. This one names every tool the server can serve and the skill that documents it, so nothing is found only by reading the raw tool list. Read the skill before the first call.

| Skill | MCP tools |
|---|---|
| `image` | `generate_image`, `edit_image`, `remove_background`, `outpaint_image` |
| `3d` | `generate_3d_model` |
| `video` | `generate_video`, `generate_animation` |
| `music-video` | `generate_music_video` |
| `film-crew` | `start_film_crew` |
| `explainer` | `generate_varkvid`, `render_varkvid`, `revise_varkvid` |
| `long-take` | `generate_long_take`, `long_take_step`, `bridge_clips` |
| `video-editor` | `make_gif`, `analyze_video_style` |
| `voice` | `generate_speech` |
| `music` | `generate_music` |
| `knowledge` | `search_knowledge_base`, `list_documents`, `get_document_outline`, `read_document_section`, `summarize_corpus`, `index_document`, `process_file`, `save_memory`, `search_memory`, `update_memory`, `delete_memory` |
| `workspace` | `find_records` |
| `research` | `web_search`, `fetch_url`, `analyze_website`, `scan`, `read_result` |
| `content` | `generate_file`, `generate_csv`, `generate_bulk_csv`, `generate_wordpress_content`, `generate_enhanced_wordpress_content` |
| `code` | `search_codebase`, `search_code`, `read_code`, `list_code_files`, `list_code_repositories`, `read_ast_node`, `get_repository_map`, `get_dependency_graph`, `analyze_code`, `codegen`, `verify_change`, `check_inbound_change`, `map_codebase`, `system_map_query`, `self_improvement_status`, `submit_improvement` (owner's switch) |
| `outreach` | `outreach_status`, `outreach_list_queue`, `outreach_draft_post`, `outreach_reject_draft`, `request_publish` |
| `schedule` | `schedule_job`, `scheduled_jobs` |
| `desktop` | `media_play`, `media_control`, `media_volume`, `media_status`; only where the owner allows them: `gui_screenshot`, `gui_click`, `gui_type`, `gui_hotkey`, `gui_locate_image`, `app_launch`, `app_focus`, `app_list`, `clipboard_get`, `clipboard_set`, `agent_task_execute` (owner's switch) |
| `chat` | `ask_guaardvark` (owner's switch) |
| `ops` | `inspect_gpu`, `read_logs`, `swarm_status` |
| any render skill | `get_generation_status`, `cancel_generation` |

A tool marked "owner's switch" or "where the owner allows" is missing from the tool list until the person turns it on; say so instead of looking for another way. A server started with `--toolset` serves one slice of this table: `media`, `knowledge`, `research`, `code`, `content`, `ops` or `desktop`.

## Rule Zero: Every job goes through a skill

Every generation, training, sync or swarm request runs through the matching skill and the tool or route it names. Do not write ad-hoc Python against the diffusion libraries, do not call ComfyUI's port directly, do not start a service with `systemctl`, do not invent a route. The skills carry the request fields the handlers actually read and the limits the models declare; an improvised call skips both and produces the wrong output or a fight for the GPU.

## Mandatory Preflight

Before the first generation in a session, establish four facts:
1. **The backend answers**: `GET ${GUAARDVARK_URL:-http://localhost:5000}/api/health`.
2. **Which plugins are running**: `GET /api/plugins/status` (needs `comfyui`, `audio_foundry`, etc.).
3. **What models are installed**: `GET /api/batch-video/models` and `GET /api/batch-image/models`.
4. **What the hardware allows**: `inspect_gpu` (MCP) shows the card, free memory, and resident plugins.

| Tier | VRAM | What this box can do |
|---|---|---|
| A, no NVIDIA GPU | none | chat, retrieval, voice in and out, coding swarm, video editor, MCP. No image/video/music/upscaling |
| B, entry GPU | 8–12 GB | plus vector retrieval, screen agents, SD/SDXL-class images, upscaling; music at 12 GB. Video: Wan 2.2 5B from 6 GB, Wan 2.2 14B image-to-video from 8 GB, the rest need 16 GB |
| C, design target | 16 GB | the whole studio: every image model, every video model except the two larger MiniMax H3 builds (24 GB and 48 GB), music and voice, LoRA training, Film Crew |
| D, headroom | 20–24 GB+ | concurrency and quality: two resident LLMs, heavier image models by default, full-batch LoRA training |

## Decision Communication Contract

- **Announce before spend**: Before any call that occupies the GPU for more than a few seconds, state in one line: the skill, the model that will run, the size or duration, the step count, and expected wall time.
- **Ask before switching**: Get a yes before changing model family, dropping step count below minimum, changing resolution/duration, dropping audio/narration, or switching from single clip to batch.
- **Never downgrade silently**: If the model is not installed or GPU is too small, say so and offer the substitute; never run a smaller model and present it as the requested one.
- **Escalate blockers in a fixed shape**: What was attempted, exact error text, likely cause, fix needing user, and what you can do meanwhile. Then stop and wait.
