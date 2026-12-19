# Guaardvark for coding agents

**Read [`AGENT_GUIDE.md`](AGENT_GUIDE.md) before acting on any Guaardvark request.** It is the operating contract: preflight, what to announce before spending the GPU, where to stop for the user, how the tools behave, prompting rules per model, and what never to do. This file is the router only.

Guaardvark is a self-hosted AI studio on the user's own GPU: image, video, music-video and Film Crew generation, voice and music, upscaling, LoRA training, model onboarding from Hugging Face, coding swarms, narrated explainers, long takes, scheduled overnight work, local knowledge, web research, code intelligence and supervised outreach. Every skill under `.agents/skills/` names the exact MCP tool or REST route it uses; do not invent an endpoint.

| The user wants | Read | Runs through |
|---|---|---|
| what can this box do, or anything is unclear | `.agents/skills/setup/SKILL.md` | health, plugins, models, `inspect_gpu` |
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

Setup, one line each:

- Claude Code: `/plugin marketplace add guaardvark/guaardvark` then `/plugin install guaardvark@guaardvark`, or from the checkout `guaardvark mcp install --skills`.
- Grok Build: `grok plugin marketplace add guaardvark/guaardvark` then `grok plugin install guaardvark --trust`; run `guaardvark mcp install` once from the checkout so the plugin's server can find it.
- Antigravity: `agy plugin install .agents/plugins/guaardvark` from the checkout, or `guaardvark mcp install --skills`. Opening this repository in Antigravity also loads it.
- Codex, Cursor, Grok, opencode, Gemini CLI, Zed, Claude Desktop: `guaardvark mcp install` from the checkout writes the MCP entry. Any other MCP client can launch `guaardvark mcp serve`. The skills are read from `.agents/skills/` in this repository.
- Backend URL: `GUAARDVARK_URL`, default `http://localhost:5000` (macOS: 5055).

Changing Guaardvark itself: `CONTRIBUTING.md`, and section 12 of the guide.
