---
name: setup
description: >-
  Connect this agent to a running Guaardvark (self-hosted AI studio) and check what it can do right now. Use first when the user mentions Guaardvark, asks to generate images/video/music/voice locally, run a Film Crew, train a LoRA, launch a swarm, or when a guaardvark MCP tool is missing or a call fails with "not reachable" / "plugin offline".
---

# Guaardvark: connect and check

Guaardvark runs on the user's own machine. Everything below is local; nothing leaves the box.

## Where it is

- Backend URL: `${GUAARDVARK_URL:-http://localhost:5000}`. The macOS default port is **5055** (AirPlay owns 5000). The web UI is on port 5173 in dev, or the same port as the backend in Docker.
- Health: !`curl -sf ${GUAARDVARK_URL:-http://localhost:5000}/api/health || curl -sf http://localhost:5055/api/health || echo "backend not reachable on 5000 or 5055"`
- Plugins: !`curl -sf ${GUAARDVARK_URL:-http://localhost:5000}/api/plugins/status || echo "plugin status unavailable"`

If the backend is not reachable, tell the user to start it from the Guaardvark checkout (`./start.sh`, or `docker compose up`), then retry. Do not try to start it yourself.

## Two ways to drive it

1. **MCP tools** (preferred when present): the `guaardvark` MCP server exposes RAG, memory, code intelligence, file processing, web search and fetch, image/video/animation/music-video/film-crew generation, narrated explainers, long takes and clip bridges, GIFs, songs and speech (`generate_music`, `generate_speech`), `get_generation_status` for any queued batch or song, scheduling for the night shift, written files and CSVs, the media player, outreach drafting and GPU/log inspection. Generation tools queue by default over MCP and return a batch id. In Claude Code they appear as `mcp__guaardvark__<tool>` after `guaardvark mcp install`, or as `mcp__plugin_guaardvark_guaardvark__<tool>` when the plugin was installed from the marketplace. Install once from the checkout (it detects Claude Code, Codex, Cursor, Grok, Antigravity, opencode, Claude Desktop, Zed and Gemini):
   ```bash
   guaardvark mcp install      # writes the server entry into every detected client
   guaardvark mcp doctor       # self-test + stale-config scan
   guaardvark mcp list-tools   # what is exposed right now
   ```
   Restart the client after installing so it re-reads its MCP config. A client that works better with a short tool list can start one named slice of the server: `guaardvark mcp serve --toolset media` (or `knowledge`, `research`, `code`, `content`, `ops`, `desktop`; `all` is the default), or set `GUAARDVARK_MCP_TOOLSET`. A tool missing from your list may be in another toolset, or held back by the owner's policy in `data/config/mcp.json` (desktop control, shell and browser tools are off unless allowed there); `guaardvark mcp list-tools` shows what is offered. Say which it is instead of working around it. Three things are off for every outside agent until the owner turns each on under Settings → Agents → Outside agents: chatting with Guaardvark's own chat (`ask_guaardvark`), starting self-improvement fixes (`submit_improvement`) and running screen tasks (`agent_task_execute`). `GET /api/settings/outside_agents` shows the switches; they are the owner's, so never turn one on yourself.
2. **REST** for everything the MCP policy does not expose (voice cloning, sound effects, upscaling, batches, cast/LoRA training, swarm launch, interconnector, plugins). Use `curl` against the backend URL. Responses are wrapped as `{"success": bool, "data": {...}, "message": str}` on most routes; a few older routes return the bare object. Read `data` when it is present.

## Before generating anything

- GPU services are plugins. Check `GET /api/plugins/status`; a generation route answers 503 when its plugin is not running. Start one with `POST /api/plugins/<id>/start` where `<id>` is `comfyui` (image + video), `audio_foundry` (voice, music, FX), `upscaling`, `lora_trainer`, `swarm`. Only one heavy model owns the GPU at a time; the orchestrator evicts Ollama for video and vice versa, so a first call after a switch is slow. `inspect_gpu` (MCP) shows who holds it.
- Installed models: `GET /api/batch-video/models` and `GET /api/batch-image/models` list every registry entry under `data.models`. The two routes mark a usable model differently: a video row has `is_ready: true`; an image row has no `is_ready` field and is usable when `availability` is `"ready"` (`is_downloaded: true`, empty `missing_files`). Check the right field before naming a model. The image route's `data.auto_model` is the model it picks when none is named. Nothing downloads without an explicit Install, so if a model is missing say so and offer `POST /api/batch-video/models/download {"model_id": "..."}` (or the image route with `{"model_path": "..."}`).
- Outputs land under `data/outputs/` in the checkout and are also served read-only over MCP as `guaardvark://outputs/...` resources.

## Skills in this pack

| Skill | Use for |
|---|---|
| image | one image, edits, cast characters, batch image runs |
| 3d | one picture or Cast sample to a textured 3D model (.glb) |
| video | one clip, image-to-video, first/last frame, batch video runs, MiniMax H3 with sound |
| long-take | one unbroken camera move of 5 to 60 seconds; a bridge of new footage between two clips |
| explainer | a narrated motion-graphics explainer (VarkVid) from a brief, script or document; CPU only |
| music-video | a song in, a beat-cut music video out, with the approval gate |
| film-crew | screenplay to finished short: writer, casting, storyboards, render, edit |
| voice | narration, TTS, consent-gated voice cloning |
| music | full songs with lyrics, instrumentals, sound effects |
| upscale | 2x to 8K upscaling of images and video |
| video-editor | edit existing clips: cut to a song's beat, trim dead air, titles, Shotcut projects; GIFs; style analysis |
| cast | Cast Library subjects and LoRA training for consistent characters |
| models | add any Hugging Face model or LoRA from a URL |
| swarm | parallel coding agents in git worktrees from a plan file |
| knowledge | the user's indexed documents, Guaardvark's records, memory |
| chat | talk to Guaardvark's own chat, where the owner switched it on |
| voice-team | Mr. McBeak: a hands-free voice team of coding assistants, and jobs they do together |
| workspace | projects, clients and websites: create, update, crawl a sitemap |
| rules | the standing rules chat follows, saved prompts, lessons |
| research | web search, reading a page, an SEO look at a page, long sources read part by part |
| content | written files, CSV tables, WordPress pages and bulk import files from the local LLM |
| code | code search, repository map, self-improvement status |
| outreach | supervised social drafts (never posts) |
| schedule | queue work for the night shift or a set time; read and change the schedule |
| desktop | the media player; screen, keyboard and app control where the owner allows it |
| ops | GPU, logs, Celery, plugins, Interconnector sync, autoresearch, infographics |
| backup | make, pin, download and restore backups |
| extensions | install a catalogued extension; which extensions and profile are loaded |
| cli | the `guaardvark` command, for checks and scripts or when MCP is not connected |
| troubleshoot | find why something is broken, stuck, slow or missing, and what fixes it |
