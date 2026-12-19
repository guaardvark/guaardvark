# Guaardvark Plugin for Antigravity

Drive a self-hosted Guaardvark AI studio from Antigravity: local image, video, music-video and Film Crew generation, voice and music, upscaling, LoRA training, Hugging Face model onboarding, agent swarms, local knowledge, code intelligence and supervised outreach, on your own GPU.

## What is Included

- **31 Agent Skills**:
  - `guaardvark-setup`: Health, plugins, models, GPU inspection.
  - `guaardvark-image`: Text-to-image, instruction edits, background cut-out, inpaint/outpaint, consistent characters.
  - `guaardvark-3d`: One picture or Cast sample to a textured 3D model (.glb), TRELLIS.2 on your GPU.
  - `guaardvark-video`: Text-to-video, image-to-video, camera motions, video batches.
  - `guaardvark-long-take`: One unbroken camera move of 5 to 60 seconds, and new footage that joins two clips.
  - `guaardvark-explainer`: Narrated motion-graphics explainers (VarkVid) from a brief, script or document, on the CPU.
  - `guaardvark-music-video`: Beat-synced music videos with Director storyboard and keyframes.
  - `guaardvark-film-crew`: Screenplay to finished short video with screenwriter, cast, cinematographer, keyframes, editor.
  - `guaardvark-voice`: Voiceover, TTS (Chatterbox, Kokoro, Piper), consent-gated voice cloning.
  - `guaardvark-music`: Song generation with vocals/instrumentals (ACE-Step) and sound effects (Stable Audio).
  - `guaardvark-upscale`: Real-ESRGAN, HAT-L, SwinIR 2x/4x/8x upscaling for image and video.
  - `guaardvark-video-editor`: Cut clips to a song's beat, trim dead air, titles and soundtrack on a clip, Shotcut projects, GIFs, style analysis.
  - `guaardvark-cast`: Consistent characters, props, Cast Library, local LoRA training.
  - `guaardvark-models`: Onboard Hugging Face checkpoints, LoRAs, and registry models.
  - `guaardvark-swarm`: Parallel coding swarms in isolated git worktrees with deterministic merging.
  - `guaardvark-schedule`: Queue work for the night shift or a set time; read and change the schedule.
  - `guaardvark-chat`: Talk to Guaardvark's own chat, where you switched it on for outside agents.
  - `guaardvark-knowledge`: Local RAG over indexed documents, semantic search, memory across chats.
  - `guaardvark-research`: Web search, page reading, an SEO look at a page, long sources read part by part.
  - `guaardvark-content`: Written files, CSV tables, WordPress pages and bulk import files from the local LLM.
  - `guaardvark-code`: Semantic code search, repository map, import dependency graph.
  - `guaardvark-outreach`: Supervised social draft queue with human review.
  - `guaardvark-desktop`: The media player; screen and app control where you allow it.
  - `guaardvark-voice-team`: Mr. McBeak, a hands-free voice team of coding assistants, and jobs they do together.
  - `guaardvark-workspace`: Projects, clients and websites: create, update, crawl a sitemap.
  - `guaardvark-rules`: The standing rules chat follows, saved prompts, lessons.
  - `guaardvark-backup`: Make, pin, download and restore backups.
  - `guaardvark-extensions`: Install a catalogued extension; see which extensions and profile are loaded.
  - `guaardvark-cli`: The `guaardvark` command, for checks and scripts or when MCP is not connected.
  - `guaardvark-troubleshoot`: Find why something is broken, stuck, slow or missing, and what fixes it.
  - `guaardvark-ops`: VRAM inspection, task logs, Celery workers, service lifecycle.
- **MCP Server (`guaardvark`)**: the tools of your local Guaardvark, under its default-deny policy (desktop, shell and browser tools stay hidden unless you allowlist them).
- **Rules (`rules/AGENTS.md`)**: Operating contract, mandatory preflight, GPU tier limits, and decision protocols.

## Installation

### In this workspace

Opening this repository in Antigravity loads the plugin in `.agents/plugins/guaardvark/`.

### Global installation (for any project)

From the Guaardvark checkout:

```bash
agy plugin install .agents/plugins/guaardvark
```

Or run `python -m backend.mcp install --skills` from the checkout, which also saves the checkout's location for the plugin's server.

## Managing the Plugin

```bash
agy plugin list                 # View installed plugins and status
agy plugin enable guaardvark    # Enable plugin
agy plugin disable guaardvark   # Disable plugin
agy plugin uninstall guaardvark # Uninstall plugin
```

## Suggested Prompts

- *"Generate an image of a cybernetic aardvark in a neon cyberpunk alley"*
- *"Inspect GPU status and resident models in Guaardvark"*
- *"Start a Film Crew production for my short screenplay"*
