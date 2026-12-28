<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/media/guaardvark-banner-dark.png">
    <img src="docs/media/guaardvark-banner-light.png" alt="Guaardvark logo: an aardvark mascot with circuit-board ears" width="280">
  </picture>
</p>

<!-- hero-video rotation: swap the bare user-attachments URL below.
     Asset registry: https://github.com/guaardvark/guaardvark/issues/64
     batman:    c6d9d18b-cfff-4ae2-8220-dc7f329fee5d
     bladevark: 158c431c-0ff8-4b25-a1b2-b5fbebdc81d4
     batvark:   b8f28582-6c1d-45b8-862e-9206a28cf103
     hey babe:  6ee72d6a-3a25-4380-92a9-a4b66e8b7e05
     in motion 3.8: e7bab24c-e92f-4f40-80df-e4ed65fa9add
     studio + android: b54e1dbd-85af-4a1e-9a92-26752de7ac43 -->

<div align="center">

# Guaardvark

**The self-hosted AI studio.** Chat with your own files, hand tasks to agents that use a real desktop and browser, run parallel coding agents, and generate video, images, music and voice. Everything runs locally, on your own GPU, and the [Android app](#android-app) runs it from your phone.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![CI](https://github.com/guaardvark/guaardvark/actions/workflows/ci.yml/badge.svg)](https://github.com/guaardvark/guaardvark/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/guaardvark?label=PyPI&color=blue)](https://pypi.org/project/guaardvark/)
[![Glama](https://glama.ai/mcp/servers/guaardvark/guaardvark/badges/score.svg)](https://glama.ai/mcp/servers/guaardvark/guaardvark)
[![GitHub stars](https://img.shields.io/github/stars/guaardvark/guaardvark?style=social)](https://github.com/guaardvark/guaardvark/stargazers)
[![Sponsor](https://img.shields.io/badge/Sponsor-Guaardvark-ff69b4?logo=github-sponsors)](https://github.com/sponsors/guaardvark)
[![GPU: NVIDIA | AMD ROCm](https://img.shields.io/badge/GPU-NVIDIA%20%7C%20AMD%20ROCm-76B900)](docs/HARDWARE.md)
[![Android app on Google Play](https://img.shields.io/badge/Google%20Play-Android%20app-34A853?logo=googleplay&logoColor=white)](https://play.google.com/store/apps/details?id=com.guaardvark.mobile)
[![Agent Skills: 31](https://img.shields.io/badge/Agent%20Skills-31-blueviolet)](.agents/skills/README.md)
[![Discord](https://img.shields.io/badge/Discord-join%20us-5865F2?logo=discord&logoColor=white)](https://discord.gg/bBjYXJxRNX)
[![Reddit: r/Guaardvark](https://img.shields.io/badge/Reddit-r%2FGuaardvark-FF4500?logo=reddit&logoColor=white)](https://www.reddit.com/r/Guaardvark/)

[Quick start](#quick-start) · [Connect your coding agent](#connect-your-coding-agent) · [Will it run on my machine?](#will-it-run-on-my-machine) · [Android app](#android-app) · [Features](#features) · [Videos](#watch-it-work) · [FAQ](#faq) · [Get involved](#get-involved) · [Full capability list](CAPABILITIES.md) · [guaardvark.com](https://guaardvark.com)

https://github.com/user-attachments/assets/b54e1dbd-85af-4a1e-9a92-26752de7ac43

</div>

> [!TIP]
> **New in 3.11:** direct a long take clip by clip, with camera moves and a note between each pair of pictures; use the LoRAs you pick on image, video and storyboard renders; press Ctrl+K to search pages, settings and files; and run it all from the [Android app](#android-app). [Release notes](https://github.com/guaardvark/guaardvark/releases/latest) · [CHANGELOG](CHANGELOG.md)

## Why Guaardvark

- **It runs on your machine.** Language models, retrieval, agents and every generator run on your own hardware, through Ollama, ComfyUI and Guaardvark's own GPU services. No cloud API keys, no per-token or per-minute fees, nothing reported home. Web access, posting and every other outbound path stay off until you switch them on or start them, and all of them are declared in one file, [`egress.json`](scripts/inbound_guard/egress.json).
- **One 16 GB card runs the whole studio.** Every image model and every video model except the two larger MiniMax H3 builds run on a single 16 GB NVIDIA card, along with chat and RAG, screen agents, coding swarms, music and voice. One orchestrator hands the GPU to each job, so a render and a language model never fight over VRAM ([what runs on 16 GB](docs/HARDWARE.md#tier-c--the-16-gb-design-target)).
- **Your coding agent can drive it.** A built-in MCP server, 31 [agent skills](.agents/skills/README.md) and plugins for Claude Code, Grok Build and Antigravity let Claude Code, Grok, Antigravity, Cursor, Codex, Gemini CLI and other agents run every flow: "make a music video from this song", "film this script", "train a LoRA of this character", "swarm this refactor".
- **You approve what matters.** Nothing posts and no voice is cloned without an explicit yes from you, and fixes Guaardvark writes for its own code wait for your review. The MCP server hides desktop, shell and browser tools unless you allowlist them.

## Quick start

**Linux with an NVIDIA GPU** ([what fits your card](#will-it-run-on-my-machine)). A fresh Ubuntu desktop has no `curl` or `git`; run `sudo apt install -y curl git` first.

```bash
curl -fsSL https://guaardvark.com/install.sh | bash
```

Then open **http://localhost:5173**. The script is [install.sh](install.sh) from this repository: it clones to `~/guaardvark` and runs `./start.sh`, which installs everything on the first run. To read it before it runs, download it first (`curl -fsSL https://guaardvark.com/install.sh -o install.sh`, read it, then `bash install.sh`), or [install by hand](#install-by-hand).

Other ways in: [Windows 11 through WSL2](INSTALL.md#install-windows-11-through-wsl2) · [Docker, on Linux or Docker Desktop for Windows 11](INSTALL.md#alternative-docker-linux) · [macOS on Apple Silicon](INSTALL.md#install-macos-apple-silicon) · [the CLI from PyPI](#cli) · [the full install guide](INSTALL.md). The current release is in the [VERSION](VERSION) file.

## Connect your coding agent

Guaardvark serves more than 50 tools over MCP and ships 31 [agent skills](.agents/skills/README.md), so the agent you already code with can ask your own GPU for a picture, a song, a music video or a swarm in plain words. Each line below points that agent at a running Guaardvark install:

```
# Claude Code: type these inside Claude Code; it asks for the path of your Guaardvark checkout
/plugin marketplace add guaardvark/guaardvark
/plugin install guaardvark@guaardvark

# Grok Build (run guaardvark mcp install in your checkout too, so it finds the server)
grok plugin marketplace add guaardvark/guaardvark
grok plugin install guaardvark --trust

# Antigravity, from your Guaardvark checkout
agy plugin install .agents/plugins/guaardvark

# Cursor, Codex, Gemini CLI, opencode, Zed and Claude Desktop: finds each one and writes its config
guaardvark mcp install
```

`guaardvark mcp doctor` explains a setup that does not answer. Desktop, shell and browser tools stay hidden from every client until you allowlist them, and Settings → Agents → Outside agents has three switches, all off, for letting a connected agent chat with Guaardvark, start self-improvement fixes or run screen tasks; the rest is in [MCP server, agent skills and agent plugins](#mcp-server-agent-skills-and-agent-plugins).

## Will it run on my machine?

| Your machine | What runs |
|---|---|
| **No GPU, or no NVIDIA card** | Chat and RAG over your files, voice in and out, the coding-agent Swarm, the video editor and the MCP server |
| **8–12 GB NVIDIA** | Adds vector RAG, screen agents, SD/SDXL-class images, upscaling, music (at 12 GB) and Wan 2.2 video: the 5B from 6 GB, the 14B image-to-video from 8 GB |
| **16 GB NVIDIA** | The whole studio: every image model, every video model except the two larger MiniMax H3 builds (24 and 48 GB), LoRA training, Film Crew and music videos |
| **20–24 GB+ NVIDIA** | Two chat models resident at once, heavier image models picked automatically, full-batch LoRA training |
| **AMD Radeon on Linux** | The ROCm image, `guaardvark/guaardvark:latest-rocm`; on an RX 7900 XTX it ran chat on a 27B model, document search, SDXL Turbo pictures and Wan 2.2 14B video |

Measured numbers per tier are in [docs/HARDWARE.md](docs/HARDWARE.md); Windows 11 and macOS are under [Platforms](#requirements).

## Android app

<p align="center"><img src="docs/media/readme/android.gif" width="100%" alt="Guaardvark on an Android phone: a picture prompt typed on the phone, then the finished picture, video and song playing in the app, and its model picker, agents, media viewer and System Map"></p>

**Your phone sends the job; the GPU in your computer does the work.** [Guaardvark Mobile](https://play.google.com/store/apps/details?id=com.guaardvark.mobile) is free on Google Play for Android 8 and newer (search the store for "guaardvark mobile"), and its source is in this repository under [`mobile/android`](mobile/android/README.md). The phone runs no models.

- **Make things.** Type a prompt for a picture, a video or a song, pick the model, and the result comes back to the phone to play, save, share, adjust or retry.
- **Chat and talk.** Streaming chat with your machine's models, pictures and documents as attachments, plan cards to approve, and hands-free voice.
- **Keep an eye on it.** Follow running jobs, watch the agent's screen live, approve or reject what is waiting for you, get a notification when a render finishes or fails, and stop everything with the kill switch.
- **The rest of the studio.** Documents, the Code Editor, the System Map, agent memory, Film Crew and music video progress, the Cast Library and the machine's settings. [The full list](mobile/android/README.md#what-is-native-and-what-opens-the-web-ui) says which parts are native and which open the web UI.

At home, add the machine by its address on your network. To use it away from home, turn on Remote Access in Settings and scan its QR code: the phone connects through your own Tailscale network, nothing is opened to the internet, and you can revoke the phone from the machine.

## Features

<p align="center"><img src="docs/media/readme/cards.gif" width="100%" alt="Cards on the Guaardvark dashboard being dragged, recoloured, folded and rearranged by the Layout button"></p>

**Card workspaces on every page.** Drag a card, give it a colour, fold it to its bar, and switch between four layouts with one button.

- **Chat with your own files.** Local RAG on pgvector: keyword and vector search fused per query, cross-encoder reranking, source citations, and retrieval that shows the chunks and scores behind an answer. Autoresearch tunes retrieval overnight. [▶ Ep 3](https://www.youtube.com/watch?v=pT_J93qTCL0)
- **Plan mode.** Turn it on with `/plan` and every request is looked into with read-only tools first, then comes back as a plan card you approve, edit or reject; approved steps run one at a time and pause when one fails. It is offered on a model only once that model passes the plan-mode test.
- **Agents on a real desktop.** Screen agents get an Ubuntu desktop of their own, see it with a vision model, click with closed-loop targeting, and work in a real browser while you watch from any page. [▶ Ep 4](https://www.youtube.com/watch?v=oMFCPXrxd_M)
- **Parallel coding agents.** A swarm of coding agents, each in its own git worktree, merged back in dependency order. Runs on Claude Code or fully locally through Ollama.
- **MCP, both ways.** An MCP server that plugs into Claude Code, Cursor, Codex, Gemini CLI, Zed and more with one command, and an MCP client so chat can use tools from other servers. [▶ Ep 21](https://www.youtube.com/watch?v=VScsEFn6ZoY) · [▶ Ep 16](https://www.youtube.com/watch?v=1qc6GZBLy5k)
- **Video generation.** 15 local video models across six families (Wan 2.2, LTX, HunyuanVideo, CogVideoX, PAN 2, and MiniMax H3 with its own soundtrack), video LoRAs, a batch queue, frame interpolation, and one click into ComfyUI. [▶ Ep 6](https://www.youtube.com/watch?v=9rae9IJhXow)
- **LoRA training and consistent characters.** Train character, environment and prop LoRAs from a few reference photos on your own GPU, import LoRAs trained elsewhere, and keep the same character across images, video, music videos and Film Crew productions. [Details](#lora-training-and-consistent-characters)
- **Images.** Z-Image, FLUX.1, FLUX 3 Klein, Krea 2, MOSS-Image, Qwen-Image 2.1, SDXL and Sana Sprint generation (Sana Sprint runs even on 8 GB cards), an Image Edit page that keeps a face across new scenes and scores the likeness, photo edits by instruction, inpainting and outpainting, and 4K/8K upscaling. [▶ Ep 5](https://www.youtube.com/watch?v=s9I_0gD9Iko)
- **Music and voice.** Full songs with vocals, sound effects, three neural text-to-speech engines, consent-gated voice cloning, and hands-free voice chat. [▶ Ep 7](https://www.youtube.com/watch?v=BXlm7p-SxtU)
- **Directors.** A beat-synced music-video director, a five-role Film Crew that turns a logline into a finished video, and a built-in video editor. [▶ Ep 8](https://www.youtube.com/watch?v=l2LqKA9GQDc) · [▶ Ep 9](https://www.youtube.com/watch?v=sq104u9N4Qg)
- **Self-improvement.** Ask how part of Guaardvark works and it answers from its own source with checked `file:line` links. A change it makes to itself is planned, checked, undone when a check fails, and one button reverts it. The System Map draws the whole codebase from its real imports. [▶ Ep 11](https://www.youtube.com/watch?v=RuduOwfy2fI) · [▶ Ep 14](https://www.youtube.com/watch?v=yEy1tVKxsF0)
- **Command center.** A GPU orchestrator, a plugin manager with a live VRAM budget, jobs and scheduling, schema-aware backups, and a multi-machine Interconnector. [▶ Ep 12](https://www.youtube.com/watch?v=A1-_ykcHOhQ)
- **Terminal and API.** The `guaardvark` [CLI](#cli) with an interactive REPL, plus REST and Socket.IO. [▶ Ep 20](https://www.youtube.com/watch?v=Z3nXVtfdlSI)

The complete, enumerated list of models, tools, plugins and pages is in **[CAPABILITIES.md](CAPABILITIES.md)**.

---

## Chat with your own files (local RAG)

<p align="center"><img src="docs/media/readme/chat.gif" width="100%" alt="A question about a film's score agreement answered in Guaardvark chat, naming the document it came from"></p>

**Chat with your files.** Answers come from your own index, from a model on your own machine, and name the document they used.

Upload documents, build a knowledge base per project, and ask questions. Answers are grounded in your files and cite where they came from.

- **Keyword and vector search in one query**, reranked by a cross-encoder that steps aside when a render needs the card.
- **Citations down to the page.** Every passage carries its file and section, and PDF passages their page.
- **Retrieval you can inspect.** Any answer can show the chunks, scores and retrieval legs behind it, and an overnight loop tunes the settings and keeps only what scores better.

<details>
<summary>Under the hood: retrieval, parsing, chunking and autoresearch</summary>

- **Hybrid retrieval.** Postgres full-text keyword search and vector search, fused with a per-query weighting that leans toward keywords for identifier-like queries and toward meaning for prose.
- **Cross-encoder reranking.** A reranker (one Install in Settings) reads the query and passage together and reorders the candidates. It is admitted against free VRAM, and a search skips it rather than compete with image or video generation. Without a GPU it runs on the CPU.
- **Layout-aware parsing.** PDF, DOCX and PPTX are parsed for reading order and section headers, and PDF passages carry the page they came from. PDF layout needs its models (one Install in Settings); until then PDFs are indexed as plain text, without sections or page numbers. (Scanned documents need OCR, which is not installed by default; they say so rather than indexing as empty.)
- **Grounded citations.** Every chunk carries its source file and section breadcrumb (and, for PDFs, the page), written into the embedded text as well, so a passage lifted from the middle of a document still says where it came from.
- **Smart chunking.** Code gets AST-informed chunks, so a function stays one chunk; prose gets semantic splitting.
- **Postgres-backed vector store.** Embeddings live in pgvector next to the rest of your data, with an ANN index and a persisted full-text index, covered by the same backups.
- **Retrieval that shows its work.** Live retrieval tests show the actual chunks and scores behind an answer ([Episode 3](https://www.youtube.com/watch?v=pT_J93qTCL0)), and every query can return a trace of which retrieval legs ran, so a degraded answer can be told apart from a bad one.
- **More:** index profiles (the same documents projected more than one way), corpus-level summaries for "what are the themes across all of this", a choice of embedding models from 300M to 4B+, entity extraction, and per-project isolation.

**Autoresearch tunes retrieval while you sleep.** An overnight loop proposes changes to chunking and retrieval settings, scores them with an LLM-as-judge harness, keeps the wins and reverts the regressions, bounded by a wall-clock budget, a run ledger and a circuit breaker. The morning report says what changed and why.

</details>

**One chat box, three speeds.** Every message goes through a three-tier router that picks the fastest path to the right answer ([Episode 2](https://www.youtube.com/watch?v=5HcSAf96j_M)):

| Tier | Name | Latency | LLM calls | When it fires |
|------|------|---------|-----------|---------------|
| 1 | **Reflex** | <100 ms | 0 | Deterministic actions such as media controls, pattern-matched with no inference |
| 2 | **Instinct** | 1–3 s | 1 | Conversation and most requests: single questions, web searches, image generation, vision |
| 3 | **Deliberation** | 5–30 s | 3–10 | Multi-step research, analysis chains, complex agent tasks (a full ReACT loop) |

Desktop and vision tools are only offered to the model while the agent screen is active.

## Agents that use a real desktop and browser

Guaardvark's agents control a **real Ubuntu desktop** (Xvfb and XFCE on display `:99`): the same Applications menu, desktop icons and taskbar you would see if you connected to the box over VNC. They see the screen through a vision model, move the mouse, click, type, browse, and check their own work. The desktop is isolated from yours: its own `XDG_DESKTOP_DIR` and `XDG_CONFIG_HOME`, so the agent's files and settings never collide with your session.

- **One vision brain.** Gemma4 sees the screen, decides the next action and returns click coordinates in a single inference call.
- **Closed-loop targeting.** The servo moves, checks where the cursor actually landed, and corrects until it is on the target, rejecting targets the model cannot really see.
- **Live reasoning.** Every step (action, target, reasoning, pivots when the loop is stuck) streams into chat as it happens and stays in history, so any run can be audited.
- **Deterministic recipes.** Common browser actions (navigation, tabs, back and forward, find, zoom, bookmarks, YouTube search) run instantly from a recipe library instead of the vision loop, and every recipe is checked against safety bounds before it loads.
- **Done means done.** The agent claims a task is finished only when it can show proof on the screen.
- **Watch it work.** A draggable, resizable viewer of the agent's desktop on any page, with a pop-out window.

<details>
<summary>Vision models and obstacle handling</summary>

| Model | Role | Coordinate system | Notes |
|-------|------|-------------------|-------|
| Gemma4 (e4b) | Sees, decides and clicks | `box_2d` normalized to 1000, `[y1,x1,y2,x2]` | Vision, reasoning and coordinates in one call |
| Moondream | Fallback eyes | 1024 px internal width | For text-only chat models that need external vision |

- **Obstacle detection** checks every step for popups, permission dialogs and notification bars before acting.
- A separate Playwright browser tool handles headless page tasks that don't need a visible screen.
- The screen agent is Linux-only; on macOS the agent tools say so and the rest of the app is unaffected.

</details>

## Parallel coding agents (Swarm)

Launch several coding agents at once, each in an isolated git worktree on its own branch. Results merge back with dependency-ordered conflict detection, optional test validation, and a live dashboard.

- **Backends:** Claude Code, or Cline/OpenClaw running fully locally on an Ollama model.
- **Flight Mode** keeps a swarm offline: tasks run on the local backend only.
- **Git worktree isolation:** every task gets its own branch and working directory, sharing one `.git` directory.
- **Dependency-aware merging:** a topological sort lands foundational changes first, with a dry-run conflict check before the real merge and tests before integration.
- **Templates** for a REST API scaffold, refactor-and-extract, test-coverage expansion, and more.
- **Live dashboard:** status, per-task logs, cost, elapsed time and disk use. Five agents run at once by default; the dashboard takes up to 20.

Film Crew runs on the same orchestrator (see [Directors](#directors-film-crew-music-videos-and-the-editor)).

## MCP server, agent skills and agent plugins

Guaardvark speaks the Model Context Protocol both ways: it exposes its tools to any MCP client, and it can call tools on other MCP servers. [Episode 21](https://www.youtube.com/watch?v=VScsEFn6ZoY) shows five coding agents (opencode on a local model, Codex, Cursor, Grok and Antigravity) making pictures, clips, songs and voices through it.

- **One-command setup.** `guaardvark mcp install` finds the agent clients on your machine (Claude Code, Codex, Cursor, Grok, Antigravity, opencode, Claude Desktop, Zed, Gemini CLI) and writes the `guaardvark` server entry into their configs, backing up existing files and leaving other entries alone. `guaardvark mcp doctor` diagnoses a broken setup with a server self-test, a real stdio handshake, and a scan for stale client configs.
- **Claude Code plugin.** `/plugin marketplace add guaardvark/guaardvark`, then `/plugin install guaardvark@guaardvark`. It asks for the path of your Guaardvark checkout, starts the MCP server from there, and loads every skill as `/guaardvark:<skill>`.
- **Grok Build plugin.** `grok plugin marketplace add guaardvark/guaardvark`, then `grok plugin install guaardvark --trust`. It installs the plugin repository at a pinned commit and loads every skill; the server finds your checkout once `guaardvark mcp install` has run there.
- **Antigravity plugin.** `agy plugin install .agents/plugins/guaardvark` from the checkout; opening the repository in Antigravity also loads it. It carries all 31 skills, the MCP server and a short operating guide.
- **Agent skills.** [`.agents/skills/`](.agents/skills/README.md) has one skill per flow (images, video, long takes, narrated explainers, video editing, image to 3D, music video, Film Crew, voice, music, upscaling, Cast and LoRA training, Hugging Face model onboarding, scheduling, swarm, knowledge, web research, written content, chat with Guaardvark, the voice team, projects and clients, rules, backups, extensions, the CLI, troubleshooting, desktop and media player, code, outreach, operations, setup) in the [Agent Skills](https://agentskills.io) format, so Claude Code, Cursor, Codex and OpenClaw know which tool to call for each job. `guaardvark mcp install --skills` links them into `~/.claude/skills` and gives Antigravity the plugin instead of a bare server entry.
- **Default-deny policy** ([`backend/mcp/config.py`](backend/mcp/config.py)): desktop control, agent control, system and shell, browser automation, test execution and MCP meta-tools are hidden unless you allowlist them, and so are tools that need approval. More than 50 tools are exposed by default (RAG, files, generation, memory, code search, web), plus read-only `guaardvark://outputs/` resources.

<details>
<summary>Serving options, the voice front end, and Guaardvark as an MCP client</summary>

- **As a server:** `guaardvark mcp serve` (stdio) or `guaardvark mcp serve --http` (streamable HTTP on `127.0.0.1:8788/mcp`, loopback-only by default). `guaardvark mcp list-tools` prints the live tool list. `--toolset media` (or `knowledge`, `research`, `code`, `content`, `ops`, `desktop`) serves the tools for that one kind of work, for a client that should see only that job; the default, `all`, serves every exposed tool, and `GUAARDVARK_MCP_TOOLSET` or `server.tools.toolset` in `data/config/mcp.json` picks one too. Generation tools queue by default and return a batch id for `get_generation_status`; every call runs under an enforced timeout.
- **Talk to it.** [Mr. McBeak](https://github.com/guaardvark/mr-mcbeak), a hands-free voice front end for Claude Code, Codex, Grok, Antigravity, Cursor and Guaardvark itself, plugs in as an extension: **Get Mr. McBeak** on the Plugins page (or `guaardvark extensions add mcbeak`) downloads it, sets it up and links it in one step; restart to finish. A Mr. McBeak card on the Plugins page starts and stops the listener, and the Voice Team tab of Voice Settings picks who answers to which name. "Hey Guaardvark" sends the question to this install's `/api/enhanced-chat`. Speech is recognised by faster-whisper and spoken by Kokoro or Piper on the same machine; the plugin listens on `127.0.0.1:8214` and stays off until you switch it on.
- **As a client:** `mcp_connect` and `mcp_execute`, with a live inventory so the chat model can find and use tools from other MCP servers by name. Audit logging, timeouts and circuit breakers are built in.

</details>

More in [docs/mcp.md](docs/mcp.md).

## Local video, image, music and voice generation

All generation runs on your GPU. No cloud APIs, no per-minute billing.

### Video generation

<p align="center"><img src="docs/media/readme/video.gif" width="100%" alt="A prompt typed into Video Gen, then finished dance clips opened one after another with their model, seed and settings"></p>

**Video Gen.** Wan 2.2 on your GPU. Every clip opens with the prompt, model, seed and settings that made it.

| Model | Type | Max duration | Native resolution | VRAM |
|-------|------|-------------|-------------------|------|
| **Wan 2.2 TI2V-5B** (default) | Text + image to video | ~5 s (up to 121 frames @ 24 fps) | 1280x704 | 6 GB |
| **Wan 2.2 14B MoE** | Text to video | 5 s (81 frames @ 16 fps) | 832x480 | 16 GB |
| **Wan 2.2 14B I2V** | Image to video | 5 s (81 frames @ 16 fps) | 832x480 | 8 GB |
| **CogVideoX-5B** | Text to video | 6 s (49 frames @ 8 fps) | 720x480 | 16 GB |
| **CogVideoX 1.5 5B I2V** | Image to video | 5 s (81 frames @ 16 fps) | 1360x768 | 16 GB |
| **LTX-2.3 Distilled FP8** | Text + image to video | ~10 s (161 frames @ 16 fps) | 768x512 | 16 GB |
| **LTX-2.5 Distilled Int8** | Text + image to video | ~10 s (161 frames @ 16 fps) | 768x512 | 16 GB |
| **HunyuanVideo 13B** (GGUF Q5) | Text to video | ~3 s (73 frames @ 24 fps, up to 129) | 848x480 | 16 GB |
| **HunyuanVideo 13B I2V** (GGUF Q5) | Image to video | ~3 s (73 frames @ 24 fps, up to 129) | 848x480 | 16 GB |
| **PAN 2** (Int8; NVFP4 for RTX 50 cards) | Text + image to video | ~5 s (121 frames @ 24 fps) | 1248x704 | 16 GB |
| **MiniMax H3** (pruned Int8) | Text, first frame, last frame, first + last frame to video **with its own stereo soundtrack** (dialogue, ambience, score) | ~7 s offered (175 frames @ 24 fps; the model trains to 15 s) | 864x480 default, 1344x768 max | 16 GB |
| **MiniMax H3 Reference** (pruned Int8) | Up to 9 images, 3 clips and 3 audio files to video with soundtrack (identity, motion, voice, editing) | same | same | same |

MiniMax H3 also comes as unpruned Int8 and BF16 builds for 24 GB and 48 GB cards, which makes 15 video models in all.

- **Resolutions** of 512, 576, 720, 1280 and 1920 px (1080p), aligned per model.
- **Quality tiers:** Fast (10 steps), Standard (30), High (40), Maximum (50). Each model declares the fewest steps it renders well at, and a preset below that floor is raised to it (Wan and MiniMax H3: 20). MiniMax H3 also offers 8- and 4-step turbo profiles through its distilled LoRAs.
- **Frame interpolation** with RIFE (1x raw, 2x frame rate, 2x plus upscale), **prompt enhancement** styles (Cinematic, Realistic, Artistic, Anime, or raw), a **low-VRAM mode** for Wan and CogVideoX, and a **batch queue** for prompt lists.
- **ComfyUI integration:** one click into the node editor for custom workflows. Wan and LTX run through ComfyUI. LTX-2.5 needs ComfyUI ≥ 0.32.0 and a one-time license accept on [Lightricks/LTX-2.5](https://huggingface.co/Lightricks/LTX-2.5) (`HF_TOKEN` in `.env`); after the download, generation stays local.
- **MiniMax H3** generates picture and sound in one pass. Guaardvark compiles your prompt into the model's structured format (numbered shots with cut times, speaker ids, tagged dialogue), and the Film Crew renders each scene as one spoken window on it. It is licensed under the MiniMax H3 Community License, which names the EU, UK, South Korea and USA as territories that need MiniMax's application form; the Video Models dialog shows the license and the link, and posts carrying H3 clips add a "Generated with MiniMax H3" line.
- Video generation needs a 16 GB-class card, except the Wan 2.2 5B (from 6 GB) and the Wan 2.2 14B image-to-video (from 8 GB); see [docs/HARDWARE.md](docs/HARDWARE.md).

### LoRA training and consistent characters

Train your own LoRAs on your own GPU and keep the same character, place or object across everything Guaardvark makes.

- **Character, environment and prop LoRAs from a few photos.** In the Cast Library, add reference photos, approve the generated samples, and train. The LoRA Trainer uses Z-Image Turbo as its default base (SDXL for older setups) and trains in bf16. A character LoRA trained from 5 photos at 512 px for 400 steps (rank 16) is about 33 MB.
- **Consistent characters.** Pick a Cast member on the Images, Video Generator or Music Video pages, or let Film Crew's Casting role assign one. Stills and keyframes are rendered with that character's LoRA, and video models animate those keyframes, so every shot starts from a frame made with the same character LoRA.
- **Import LoRAs trained elsewhere.** Attach a `.safetensors` LoRA from Ostris AI-Toolkit, kohya or diffusers/PEFT to a Cast member; Z-Image Turbo and FLUX.1 Dev layouts are accepted, and the key layout is checked before it is stored.
- **Video LoRAs.** Add a video LoRA from its Hugging Face URL for the model it was trained on and pick it in the Video Generator; it loads into the Wan 2.2, LTX, HunyuanVideo or MiniMax H3 workflow in ComfyUI. Speed LoRAs are in the catalog: 8- and 4-step turbo profiles for MiniMax H3 and an experimental 4-step Lightning profile for Wan 2.2 14B.
- **Image LoRAs** from Hugging Face are added the same way and offered only for the models they fit.

### Images and upscaling

- **Image generation** with Z-Image, FLUX.1, FLUX 3 Klein, Krea 2, MOSS-Image, Qwen-Image 2.1, SDXL, Sana Sprint and Stable Diffusion 1.5 fine-tunes, batch runs from a prompt list or CSV, and anatomy controls. Qwen-Image 2.1 is licensed for non-commercial use.
- **New scene, same face** on the Image Edit page: up to three photos of one person, a face check and consent step for each, a measured likeness score on the result, and a way to put the face on one person in a group scene.
- **Photo editing** by instruction (Qwen-Image-Edit, FLUX.1 Kontext), inpainting, outpainting and background removal, from the Images pages or straight from chat.
- **Add any Hugging Face model** (checkpoint or LoRA) from its URL.
- **4K and 8K upscaling** on the GPU with nine models. 4x Foolhardy Remacri is the default, and HAT-L, 4x-UltraSharp and anime-tuned Real-ESRGAN variants install from the Upscaling page: two-pass mode, FP16/BF16 with optional `torch.compile`, frame-by-frame video upscaling, and an optional watch folder. The model table is in [CAPABILITIES.md](CAPABILITIES.md#gpu-image--video-upscaling).

### Music, sound and voice

The Audio Foundry plugin runs three audio backends with shared GPU arbitration, so they don't trample each other or fight Ollama for VRAM.

- **Music:** ACE-Step v1 (3.5B) writes full songs with vocals, or instrumentals. Pick genre, mood and instrument chips; the wand beside the style box rewrites them and your plain English into ACE-Step's tag vocabulary, in the box, when you click it. ACE-Step 1.5 is an optional install. Its Polish step leaves your lyrics as written and fills in tempo, key, meter, language and length. A style that describes a sound goes to the model as written, so the same request comes out the same way; a style that names a song, a film or an artist, or asks for something, is turned into a description of its sound, which you read and edit before composing; with Polish off they go straight to the model, and the same seed gives the same song, bit for bit. ACE-Step's own planner is still under Advanced Settings for when you want it to write the lyrics. Songs with words are sung in English unless the lyrics or the style are in another language ("sung in Spanish"), or you pick one under Language. MiniMax Music 3 is a second optional install, through ComfyUI: songs with vocals from a caption and tagged lyrics, up to about 5 minutes.
- **FX Lab:** Stable Audio Open for sound effects and short ambient pieces.
- **Neural voice:** Chatterbox as the main text-to-speech engine, Kokoro as a fast fallback, and Piper for narration. Used for chat narration, lines spoken in chat ("say this out loud"), video voiceover and voice chat.
- **Voice cloning:** opt-in, behind an explicit consent prompt before any clone is created or used. Reference clips stay under your control, and nothing is cloned from incidental audio.
- **Voice chat:** local Whisper speech-to-text, one microphone for the whole app, hands-free conversation, and a narrate button on every chat reply.
- Generated audio opens in an in-app player.

### Directors: Film Crew, music videos and the editor

<p align="center"><img src="docs/media/readme/film.gif" width="100%" alt="A finished Film Crew short playing, then its pipeline and approved storyboard"></p>

**Film Crew.** A logline becomes a script, a cast, a storyboard you approve shot by shot, and a finished short.

**Film Crew** turns a one-line idea into a finished video with five roles, with human checkpoints at casting and storyboard ([Episode 9](https://www.youtube.com/watch?v=sq104u9N4Qg)):

| Role | What it does |
|------|--------------|
| **Screenwriter** | Writes the script and scene breakdown from a logline |
| **Casting** | Assigns characters to LoRAs from the Cast Library, or to stock characters |
| **Cinematographer** | Produces a shot list with camera moves, framing and lens choices |
| **Storyboard** | Generates keyframe images for every shot |
| **Editor** | Assembles the generated clips into the finished video |

**Music videos, cut on the beat** ([Episode 8](https://www.youtube.com/watch?v=l2LqKA9GQDc)). Give it a song, a style prompt and a short narrative. Guaardvark analyzes the tempo and beats, writes a distinct prompt for every cut, renders a storyboard still per cut (with optional character LoRAs for identity), and stops for your approval before any GPU time is spent on video. Then it animates each still with an image-to-video model and assembles the clips so they land on the beat, with RIFE frame interpolation for smooth motion. Assembly uses `melt` from Shotcut (setup in [`plugins/video_editor/README.md`](plugins/video_editor/README.md)).

**Video editor.** One page for long takes and cuts. Build a take clip by clip, then on the Cut card list clips, put a song under them and press Arrange for me: the Art Director watches the clips and lays them over the song, you adjust it with director's notes, and Make the video writes an MLT project and an MP4 into your library, with undo and keyboard shortcuts. The Captions card places text in nine positions with `ffmpeg drawtext`.

## Self-improvement, System Map and code intelligence

<p align="center"><img src="docs/media/readme/map.gif" width="100%" alt="The System Map lighting up layers of the codebase, zooming into modules, finding one by name and jumping to a finding"></p>

**System Map.** Every module drawn from its real imports: light up a layer, find a module, jump from a finding to the exact code.

- **Self-improvement.** Guaardvark runs its own tests, sends a code agent to read the failure and the source, drafts a fix, verifies it, and stages it as a pending fix for your review; applying fixes on its own stays off unless you turn it on. Three modes: scheduled (every six hours), reactive (after repeated server errors) and directed (tasks you give it). A codebase lock stops all changes, and what it learns can be shared with your other machines over the Interconnector ([Episode 11](https://www.youtube.com/watch?v=RuduOwfy2fI)).
- **Self-analysis and self-edits.** A question about Guaardvark itself ("where does the seed box keep its value?") starts from the System Map: the files most likely involved, the functions read by name, their callers and tests. Each `file:line` in the answer is checked against the file. A change to its own code is planned first, copies the files it touches to a restore point, runs a syntax check, an import check and the tests that cover those files, and puts them back if one fails. Revert is on the chat card and on the Self-improvement page.
- **System Map.** A force-directed constellation of every Python and JavaScript module in the checkout, drawn from its real imports, with lifecycle tags (active, dormant, auto-loaded, test, script, config) and ranked findings you can hand to the self-improvement agent, which stages a proposed fix for your review. Ask it about the code with `system_map_query` in chat or over MCP, or `/sysmap <question>`: where a feature lives, what calls a function, what depends on a module, which tests to run after changing it ([Episode 14](https://www.youtube.com/watch?v=yEy1tVKxsF0)).
- **Code intelligence.** A Monaco code editor with tabs and an assistant pane, repository maps, dependency graphs and AST-aware search (`get_repository_map`, `read_ast_node`, `search_code`, also over MCP). Every AI code write goes through one verified exact-replacement gate behind the codebase lock.

## Privacy and safety

> [!IMPORTANT]
> Every outbound path Guaardvark has is declared in one file, [`egress.json`](scripts/inbound_guard/egress.json), and each stays off until a setting or a person turns it on. Posts, voice clones and Guaardvark's fixes to its own code wait for your yes. Release tags are signed with hardware keys, and the installer checks the signature before it runs anything.

- **Local by default.** Your data, models, LoRAs and generated media stay on your machine unless you choose to send them. Every outbound path is declared in [`scripts/inbound_guard/egress.json`](scripts/inbound_guard/egress.json) and is off until a setting or a person turns it on: models download when you install one or first use one that isn't on disk, and web access is a switch in Settings, off by default.
- **Counting is yours to turn on.** Settings → Data → Count this install is off unless you switch it on. When on, it sends one message a day to count.guaardvark.com: a random id made on your machine, the Guaardvark version, the OS family and the install kind (native, Docker or WSL), shown in Settings exactly as sent. Nothing about your chats, files, models or prompts. Forget asks for this install's counts to be deleted.
- **Works offline.** With models downloaded, chat, RAG, agents and generation run without internet, and the Swarm has a dedicated Flight Mode.
- **Approvals.** Nothing posts and no held code lands without a person: outreach drafts and posts to your accounts wait on the Outreach page, held code changes on the Self-Improvement page.
- **What a chat model can reach.** Python and JavaScript the model writes run with no network (inside a bubblewrap network namespace on Linux; where none can be made they do not run) unless Web access and its "+ Code it runs" option are both on in Settings → Chat; turning Web access off, or the kill switch, turns that option off too. Web fetches go only to sites named in the chat or returned by a search made in it. A self-edit that names an outside host, imports a hosted AI client or turns off TLS checks shows an approval card every time.
- **MCP default-deny.** Desktop, agent control, shell, browser and test tools are hidden from MCP clients unless you allowlist them.
- **Signed releases.** Release tags are signed with hardware security keys, and `install.sh` and the updater install a release only when its signature checks out against [`packaging/release-signers`](packaging/release-signers). To check a tag yourself, compare these fingerprints with `ssh-keygen -lf` on that file's keys:
  - `SHA256:PRbR9/FdWP02esftH0rGbJD56mzuyPQ562fees1/q6E` (release key A, ED25519-SK)
  - `SHA256:GStyjsg0Pf0kgpWKzOEX+HgtQUMlGrFx61n6s/tqpS0` (release key B, ECDSA-SK)
- **Inbound guard.** [`scripts/check_inbound.py`](scripts/check_inbound.py) reads code before it lands, in pull requests and inside the product, and in Enforce mode holds risky changes for a person to read.
- **Uncle Claude** is an optional second opinion and code reviewer that calls Anthropic's API. Without an `ANTHROPIC_API_KEY` in the environment it sends nothing. With a key, it runs only when you start it, unless you change one of two settings (what each one sends is below).

<details>
<summary>What Uncle Claude sends, and when</summary>

- **When you start it:** `/claude …` in chat sends that message and the last 10 messages; Test connection sends a fixed test line; advice you ask for sends your GPU memory figures; a code change the agent makes at your request is sent for review as a file excerpt (up to 3,000 characters) and the diff.
- **Escalation: Always** (Settings, off by default): every chat message and the last 10 turns go to Anthropic, and Claude's answer replaces the local one.
- **Scheduled sends** (Settings → Uncle Claude, off by default): advice twice a day (the time, node id, GPU name and memory) and reviews of changes the self-improvement loop makes on its own (a source excerpt and the diff).
- A review never applies anything; staged fixes still wait for you. Usage is counted against a monthly token budget.

</details>

See [SECURITY.md](SECURITY.md) to report a vulnerability.

## More built in

<p align="center"><img src="docs/media/readme/memory.gif" width="100%" alt="Chat told to remember brand colours, a new chat recalling them, the saved memory on the Agent Memory page, then the Rules page"></p>

**Memory and rules.** Say "remember this" once and a new chat still knows it. Each memory is listed with its type, source and tags, to edit or delete.

- **Supervised outreach.** Drafts replies to threads on Reddit, YouTube, Discord and Facebook from the thread itself and a pitch sheet you write, graded for relevance before they reach the queue, with nothing posted until you approve it. Approved Reddit, YouTube and Facebook posts go out from a queue on their own, one at a time, through the agent's browser or through YouTube's official API for a channel you connect. Kill switch, per-platform cadence limits and a JSONL audit trail.
- **Files and projects.** A desktop-style file manager (folders as windows, drag and drop, right-click menus) with clients, projects, websites and notes linked together and indexed recursively. Files stream into the browser's own players and viewers, so video plays without a codec pack and PDFs start rendering before they finish downloading.
- **Rules, prompts, lessons and memory.** Portable rule bundles, lessons that teach the agent from a good run, and "remember …" notes that carry across chats.
- **Social posting.** Connect Bluesky, Discord, LinkedIn, Mastodon, Telegram and YouTube accounts; posts wait for your approval, can be edited first, and can be scheduled.
- **Discord bot** plugin for chat, `/imagine` images and search against your own install, with a public mode for installs that hold private data.
- **WordPress** (opt-in): pull pages and posts from your sites, generate content in bulk, and push it back.
- **Multi-machine Interconnector.** Master and client nodes with approval gates, code and data sync, and shared learnings.
- **Operations.** Jobs and scheduling (Celery beat), schema-aware backup and restore, live GPU and CPU monitoring, and 11 first-party plugins with health checks and a GPU memory orchestrator.

<details>
<summary>How supervised outreach works</summary>

1. **Discover.** The agent scouts target threads from a URL you paste or from platform entry points (subscribed subreddits, Discord channels, Facebook groups).
2. **Context.** For each candidate it fetches the post and top comments: Reddit through its JSON API, Discord and Facebook through the agent's logged-in Firefox session, with a vision-model fallback when page selectors drift.
3. **Draft.** Your local model writes a reply from the thread and your pitch sheet (`data/agent/PITCH.md`), shaped by one configurable persona (voice, expertise, citation style, what never to say).
4. **Grade.** Every draft is scored against a relevance and quality rubric; anything below the threshold is dropped. Generic "great post!" replies don't survive.
5. **Review.** Drafts land in a queue. Nothing posts without your approval, and there is no setting that changes that.
6. **Post.** Approved Discord replies go out through the Discord bot. Approved Reddit comments and link posts and Facebook comments join a posting queue and go out on their own through the agent's logged-in browser: oldest first, one at a time, cadence-gated, with nothing to press and nothing to watch (the Agent Screen shows each post if you want to see it). YouTube comments work the same way unless you connect a channel under Accounts on the Outreach page and switch comments on for it; then the queue sends them through YouTube's official API, with no browser involved. **Post now** on the Outreach page sends one draft ahead of the queue, and rejecting a draft or stopping posting before the submit step keeps it from going out. The Reddit and Facebook posters read the page at every step: they check the browser is still on the approved post, read the text back out of the box before submitting, and count a post only once it shows on the page. `/outreach …` in chat or `guaardvark outreach "…"` runs recon and drafting; posting still needs your approval. X and LinkedIn are not offered: both forbid driving an account with browser automation.

Safety: a system-wide kill switch stops every pipeline mid-flight; every post needs a person's approval; at most one post per 30 minutes per platform; every scout, draft, grade, approval, rejection, post and failure is recorded in a JSONL audit trail. Manual draft mode and on-demand passes for one platform or subreddit are available from the UI.

</details>

## How Guaardvark compares

The local-AI ecosystem has excellent tools for every slice: chat UIs, RAG workspaces, node-graph media pipelines, coding agents, assistant gateways. Guaardvark's bet is different: **one install on one GPU that is the whole studio**, with one GPU orchestrator arbitrating all of it.

| Capability | Chat UIs | RAG apps | Node graphs | Coding agents | Assistant gateways | **Guaardvark** |
|---|:---:|:---:|:---:|:---:|:---:|:---|
| Local chat + RAG | core | core | — | — | via tools | core ([Ep 3](https://www.youtube.com/watch?v=pT_J93qTCL0)) |
| Media production (video · image · music · voice) | — | — | image/video graphs | — | via connected tools | core, with director engines ([Eps 5–9](https://www.youtube.com/playlist?list=PLYycooXIy1Qs)) |
| Agents on a real desktop | — | — | — | — | browser/tool use | core ([Ep 4](https://www.youtube.com/watch?v=oMFCPXrxd_M)) |
| Parallel coding swarms | — | — | — | usually one agent | — | up to 20 in git worktrees |
| Self-improvement behind human gates | — | — | — | — | — | core ([Ep 11](https://www.youtube.com/watch?v=RuduOwfy2fI)) |
| One-GPU resource arbitration | — | — | — | — | — | core ([Ep 12](https://www.youtube.com/watch?v=A1-_ykcHOhQ)) |
| Integrations and plugins | varies | varies | **enormous** | growing | **enormous** | 11 first-party plugins, plus MCP both ways |
| Hosted or mobile option | often | often | often | often | often | [Android app](#android-app) for your own machine; no hosted version, by design |

*Columns describe the typical shape of each category, not any single project; several projects exceed their category in places.*

If you need one slice, use the excellent specialist: a chat UI like Open WebUI, a node graph like ComfyUI (Guaardvark hands off to it with one click), a RAG workspace like AnythingLLM. Guaardvark is for when you want the whole studio on one box.

| | Cloud platforms | **Guaardvark** |
|---|---|---|
| **Where your data lives** | Their servers | Your machine |
| **Per-token or per-minute fees** | Always on the meter | None. Generate all night if you want. |
| **Content policy** | Their rules | Your rules |
| **Custom models and LoRAs** | Whatever they expose | Ollama models including your own GGUF files, LoRAs you train or add from Hugging Face, a choice of embedding models |
| **Works offline** | No | Yes, once models are downloaded |
| **Agents drive a real desktop** | Sandboxed browsers | Real Ubuntu/XFCE on your hardware |
| **Swarms of parallel agents** | Per-task billing | Up to 20 in parallel; the only cost is power |
| **Multi-machine clusters** | "Talk to sales" | Built in: master/client with approval gates |

<details>
<summary>Agent-driven media tools, side by side (as of October 2026)</summary>

A newer category: the coding agent runs the studio. As of October 2026, from each project's own repository or site.

| | [OpenMontage](https://github.com/calesthio/OpenMontage) | [Nomi](https://github.com/aqm857886159/Nomi) | [Maestro](https://github.com/Blizaine/Maestro) | [Comfy MCP](https://github.com/Comfy-Org/comfy-mcp) | [Promptus](https://promptus.ai) / [LocalForge](https://offlinecreator.com) / [SimpliGen](https://www.simpligen.io) | **Guaardvark** |
|---|---|---|---|---|---|---|
| What it is | Agentic video production system: 12 pipelines and 100+ tools driven by your coding assistant | Desktop AI video workbench with 24 MCP tools | Local video, image, music and voice studio with a Director mode and a timeline editor | Comfy Org's official MCP servers: local (beta, 40 tools) and Comfy Cloud | One-click image and video apps, about $32–$97 one-time | The whole studio, driven by your agent, the CLI or the Studio UI |
| Generation runs | Cloud APIs, or local models (Wan, Hunyuan, LTX, Stable Diffusion) with no API keys | Your local ComfyUI or cloud providers | Local (built on WanGP) | Your ComfyUI, or Comfy Cloud on subscription | Local; Promptus and SimpliGen also sell cloud credits | Local |
| Agent driving it | Skills, instruction files and a CLI (Claude Code, Cursor, Codex, Copilot, Windsurf) | MCP (Claude Code, Codex, Cursor) | In-app local LLM planner | MCP: runs workflows, installs nodes, downloads models, manages ComfyUI | — | MCP (more than 50 tools), 31 skills, a CLI, and the built-in agent brain |
| Music, voice, voice clone | Music through cloud services; speech local (Piper) or cloud | Speech dubbing through OpenAI-compatible or cloud endpoints | Music (ACE-Step, MiniMax-Music3, YuE2), speech, voice cloning | Through ComfyUI nodes (ACE-Step music; speech through partner or community nodes) | Promptus lists music for its upcoming local app | ACE-Step songs, Stable Audio Open effects, three TTS engines, consent-gated voice cloning |
| Film crew, director, storyboard | Pipelines, a storyboard approval gate, a live board, director skills | Storyboard, a 3D director for posing characters and cameras, a timeline | Director mode, multi-track editor | Workflow templates | — | Five-role Film Crew, beat-synced music-video director, video editor |
| Coding swarm, screen agents, outreach, RAG | — | — | — | — | — | Built in |
| LoRA, upscaling, Hugging Face models | Real-ESRGAN upscaling | ComfyUI LoRA picker, upscale inputs | CivitAI LoRA browser, music-style training, upscaling, Hugging Face downloads | Downloads models and LoRAs from Hugging Face or CivitAI URLs; upscale workflows | — | LoRA training (character, environment, prop) and import, video and image LoRAs, upscaling, models and LoRAs from Hugging Face URLs |
| OS | macOS, Linux, Windows | macOS, Windows | Windows, Linux; NVIDIA; via Pinokio | macOS, Linux, Windows | Windows (all three), macOS (Promptus, LocalForge), Linux (LocalForge) | Linux; Windows 11 through WSL2 (NVIDIA); Apple Silicon partial (Metal) |
| License | AGPL-3.0 | AGPL-3.0 | WanGP Non-Commercial | AGPL-3.0 or commercial | Proprietary | MIT |

*"—" means the project's own docs don't list it. Every cell can be checked at the linked repository or site; corrections are welcome in an issue.*

</details>

## Watch it work

Short screen recordings of the real system doing real work, narrated by its own local speech engine. **[Watch the full playlist](https://www.youtube.com/playlist?list=PLYycooXIy1Qs).**

**In motion** ([watch, 0:43](https://www.youtube.com/watch?v=uzMIYsmd9Fg)): card workspaces, chat with your files, Video Gen and Film Crew, recorded on one machine and cut to "One Machine" (the song was made in Suno).

| Episode | What it shows |
|---|---|
| [**21 · Five coding agents, one studio**](https://www.youtube.com/watch?v=VScsEFn6ZoY) (2:45) | opencode on a local model, Codex, Cursor, Grok and Antigravity each use Guaardvark's MCP tools; every picture, clip, song and voice is made on the local machine |
| [**20 · The whole studio from the command line**](https://www.youtube.com/watch?v=Z3nXVtfdlSI) (4:14) | One command for everything: requests in plain words, engines started on request, answers from your own files, search with real scores, images in the terminal, batches from a file, video, speech, a song, and 53 tools handed to other AI agents |
| [**19 · Everything new in 2.9**](https://www.youtube.com/watch?v=RSFDHY39lwI) (3:50) | A thumbs up that teaches, web pages read for you, MCP tools from chat, photo edits in chat, video with its own voice |
| [**16 · MCP for any client**](https://www.youtube.com/watch?v=1qc6GZBLy5k) | Plug Guaardvark into any MCP client |
| [**14 · A map of everything**](https://www.youtube.com/watch?v=yEy1tVKxsF0) | Every module drawn from its real imports; findings that carry their own fix |
| [**13 · The new front door**](https://www.youtube.com/watch?v=3-3XHJHHVmA) | The Workspaces bar, and everything new since the first series |
| [**12 · Command center**](https://www.youtube.com/watch?v=A1-_ykcHOhQ) | See everything, gate everything, kill everything |
| [**11 · Self-repair**](https://www.youtube.com/watch?v=RuduOwfy2fI) | It fixes its own code, behind a gate you control |
| [**9 · Film Crew**](https://www.youtube.com/watch?v=sq104u9N4Qg) | Script, cast, storyboard, cut |
| [**8 · Music video**](https://www.youtube.com/watch?v=l2LqKA9GQDc) | Drop a song, get a film |
| [**7 · Voice clone**](https://www.youtube.com/watch?v=BXlm7p-SxtU) | Consent-gated and self-checking |
| [**6 · Video generation**](https://www.youtube.com/watch?v=9rae9IJhXow) | Seven models, one GPU |
| [**5 · Image generation**](https://www.youtube.com/watch?v=s9I_0gD9Iko) | One prompt, a whole story |
| [**4 · Screen agent**](https://www.youtube.com/watch?v=oMFCPXrxd_M) | Its own desktop, eyes and hands |
| [**3 · File desktop**](https://www.youtube.com/watch?v=pT_J93qTCL0) | Your files get a desktop, plus RAG that shows its work |
| [**2 · Chat brain**](https://www.youtube.com/watch?v=5HcSAf96j_M) | One chat box, three speeds |

**Beat-synced music video** ([watch the short](https://www.youtube.com/shorts/rh0LJRK_jAM)): one style prompt and a short narrative, then go. Guaardvark wrote every shot prompt, generated the storyboards, rendered the clips and cut them to the beat it detected in the song. (The glitch effect was added afterwards in Shotcut, and the song was made in Suno.)

More screenshots are on [guaardvark.com](https://guaardvark.com).

---

## Requirements

| Dependency | Version | Notes |
|-----------|---------|-------|
| Python | 3.12 only | Backend. 3.13/3.14 are not supported yet: the ML stack (numpy<2.0, mediapipe, basicsr/gfpgan) has no wheels for them. `./start.sh` installs 3.12 for you. |
| Node.js | 20.19+ or 22.12+ | Frontend build (Vite 8). On Linux, `start.sh` installs Node 26 LTS to `~/.local/node` when the system one is older. |
| PostgreSQL | 14+ | Auto-installed |
| Redis | 5.0+ | Auto-installed |
| Ollama | latest | Local LLM inference |
| CUDA GPU | 8 GB+ VRAM | 16 GB recommended for video generation |

**Which tier is your machine?** **[docs/HARDWARE.md](docs/HARDWARE.md)** says what runs CPU-only, on 8–12 GB, on the 16 GB design target, and with 24 GB+ of headroom.

| Feature | Minimum | Recommended |
|---------|---------|-------------|
| Chat + RAG | 4 GB | 8 GB |
| Image generation | 6 GB | 12 GB |
| Wan 2.2 5B video | 6 GB* | 12 GB |
| Wan 2.2 14B image-to-video | 8 GB* | 16 GB |
| Wan 2.2 14B text-to-video | 16 GB | 16 GB |
| CogVideoX-5B video | 16 GB | 20 GB |
| Upscaling | 0.5 GB | 2–4 GB |

\* Below 12 GB (5B) and 16 GB (14B image-to-video), the weights the card cannot hold stay in system memory and pass through the card as it samples. Both floors were measured on a 16 GB card with a second process holding all but 6 GB or 8 GB and 59 GB of system memory, not yet on a real 6 or 8 GB card. Every other video family needs a 16 GB-class card; see [docs/HARDWARE.md](docs/HARDWARE.md).

**Platforms.** Linux with one NVIDIA card is the primary target. Apple Silicon is supported, with GPU features arriving through Metal (what works today is in [INSTALL.md](INSTALL.md#install-macos-apple-silicon)). Windows 11 runs it through WSL2 or Docker Desktop on an NVIDIA card ([INSTALL.md](INSTALL.md#install-windows-11-through-wsl2)). AMD Radeon cards on Linux run the published ROCm image, `guaardvark/guaardvark:latest-rocm`: on an RX 7900 XTX it ran chat with a 27B model, document search, SDXL Turbo pictures and Wan 2.2 14B video ([AMD in HARDWARE.md](docs/HARDWARE.md#amd-rocm), [Podman Quadlet setup](docker/quadlet/README.md)).

## Running Guaardvark

### Install by hand

```bash
git clone https://github.com/guaardvark/guaardvark.git
cd guaardvark
./start.sh
```

The one-line installer does the same, cloning to `~/guaardvark` (override with `GUAARDVARK_HOME=/path`); re-running it updates an existing install. The first run handles everything: Python 3.12, the virtualenv, Node dependencies, PostgreSQL, Redis, Ollama, Whisper.cpp, database migrations, the frontend build and all services. It asks for your system password once for PostgreSQL setup (and, on fresh Linux installs, optionally for apt packages).

| Service | URL (defaults; see `.env` for `VITE_PORT` / `FLASK_PORT`) |
|---------|-----|
| Web UI | http://localhost:5173 |
| API | http://localhost:5000 (macOS: 5055) |
| Health check | http://localhost:5000/api/health (macOS: 5055) |

```bash
./start.sh                    # Full startup with health checks
./start.sh --fast             # Reuse venv + node_modules as they are: no installs, no frontend build, no preflight
./start.sh --test             # Health diagnostics
./start.sh --plugins          # Start all enabled plugins
./start.sh --external-ollama  # You run Ollama yourself; never started or stopped by these scripts
./stop.sh                     # Stop Guaardvark (and only the Ollama that start.sh launched)
./stop.sh --keep-ollama       # Stop Guaardvark, leave Ollama running whoever started it
./stop.sh --all               # Also stop your own `ollama serve` and the systemd service
```

An Ollama already running before `./start.sh` is adopted, not restarted, and left running on `./stop.sh`. To make either policy permanent, flip the switches in Settings → Product Profile → Ollama, or set `GUAARDVARK_OLLAMA_KEEP_RUNNING=1` / `GUAARDVARK_OLLAMA_EXTERNAL=1` in `.env`.

### Pick a profile

The first start asks what Guaardvark is for here. **Creator** lists the media workflow (image, video, audio, Film Crew, LoRA, upscaling) and leaves agents, the knowledge index, outreach and automation installed but out of the way; **Workstation** is everything. Either is a starting point, not a ceiling: switch in Settings → Product Profile, or run `./start.sh --profile creator`. Details are in [`backend/profiles/README.md`](backend/profiles/README.md); building a distribution of your own is [`docs/EXTENSIONS.md`](docs/EXTENSIONS.md).

### Find your way around

Much of the interface is one right-click, drag or key away: menus on dashboard cards and most lists, cards you move and resize, files dropped straight into Files or an image into chat, a floating chat that knows which page you are on, hands-free voice, and `?` for the keyboard shortcuts. **[docs/interface.md](docs/interface.md)** walks through all of it.

### Making it fast

Chat and agent latency depend on a few settings, all in **Settings** unless noted. The defaults favor visibility while you learn the system; flip these once you trust it:

- **Thinking mode off.** Extended reasoning (`/thinking`, or the chat-thinking default in Settings) adds a long deliberation pass to every turn. Off, simple turns answer in a second or two.
- **Developer toggles off.** *RAG Debug*, *Verbose Logging* and *LLM Debug* each add per-request work.
- **Pick one reliable model and stay on it.** Every model switch evicts and reloads weights on the GPU. A single mid-size model that stays resident beats a bigger one that thrashes.
- **Mind the VRAM neighbors.** Renders wait for the card, but idle services holding VRAM (voice models, image pipelines) slow everything's admission. The Plugins page shows who holds what.

## CLI

<p align="center"><img src="docs/media/readme/cli.gif" width="100%" alt="The guaardvark command in a terminal: status, a document search with reranker scores, the REPL logo, an answer from an indexed agreement, and an image generated inside the terminal"></p>

**The `guaardvark` CLI.** Status, search with reranker scores, the REPL, answers from your files, and pictures drawn right in the terminal.

```bash
pip install guaardvark
```

The package is the `guaardvark` command, built with Typer, Rich and prompt_toolkit ([Episode 20](https://www.youtube.com/watch?v=Z3nXVtfdlSI) walks through it). It talks to a running backend on the configured port, or starts one with `start.sh` from a checkout it finds through `GUAARDVARK_ROOT` or the current directory; with no checkout it stops with "Guaardvark installation not found". An MCP client can start the server with `guaardvark mcp serve` from a pip install plus a checkout.

```bash
guaardvark                              # Interactive REPL
guaardvark status                       # System dashboard
guaardvark chat "explain this codebase" # Chat with RAG context
guaardvark search "query"               # Semantic search
guaardvark files upload report.pdf      # Upload and index
guaardvark images generate "a brass telescope" --wait --save telescope.png
guaardvark plugins list                 # ComfyUI / Ollama / …
guaardvark gpu status                   # VRAM and owner lock
guaardvark mcp install --client cursor  # Wire Guaardvark into Cursor
guaardvark completion zsh               # Shell completion script
```

<details>
<summary>REPL slash commands, themes and config</summary>

```
/imagine <prompt>       Generate an image (inline preview in Kitty/iTerm)
/video <prompt>         Generate a video from text
/voice <text>           Text-to-speech (plays locally)
/agent [on|off|shot]    Screen-agent mode; shot = desktop screenshot
/web [images|chat]      Open the web UI on the real frontend port
/ingest <path>          Index files or directories for RAG
/plugins list|start     GPU / service plugins
/gpu status|release     VRAM and owner lock
/audio tts|music|sfx    Audio Foundry
/swarm run <prompt>     Parallel agents in worktrees
/lessons begin|end      Lesson pearls
/skills                 List SKILL.md files
/help [query]           Full command reference, or one command
```

Tab completion works with or without a leading `/`; `/help imagine` shows one command; unknown commands suggest a close match. While a reply is on its way, a status line says what is happening and for how long (`⠋ Searching the web… · 14s · esc to stop`); piped and `--json` output never show it, and `GUAARDVARK_NO_SPINNER=1` turns it off in a terminal too.

Scripting: `--json` returns one envelope on stdout, `{"status": "success", "data": …}` or `{"status": "error", "error": {"code", "message"}}`; without it, a piped command writes its error to stderr. Exit codes: `0` done, `1` error, `2` usage, `3` server unreachable, `4` not found, `5` not authorized, `6` job failed or cancelled, `7` timed out.

Config: `~/.guaardvark/cli.json` (legacy `~/.llx/config.json` is still read). Themes: `default`, `teal`, `musk`, `hacker`, `vader`, `guaardvark`, `blacktie`, `day`, `auto`. Short terminals get a compact aardvark banner.

</details>

## Architecture

```mermaid
flowchart LR
  subgraph clients [" "]
    UI["Web Studio<br/>localhost:5173"]
    CLI["guaardvark CLI"]
    AG["Coding agents<br/>Claude Code · Cursor · Codex · Grok · Gemini CLI"]
  end
  UI -- "HTTP + Socket.IO" --> API["Flask API<br/>AgentBrain: Reflex · Instinct · Deliberation"]
  CLI -- HTTP --> API
  AG -- "MCP, stdio or HTTP" --> MCP["MCP server<br/>default-deny"]
  API --> TOOLS["Tool registry"]
  MCP --> TOOLS
  API --> DB[("PostgreSQL + pgvector")]
  TOOLS --> JOBS["Celery jobs<br/>(Redis)"]
  TOOLS --> GPU{{"GPU memory orchestrator<br/>hands the card to each job"}}
  JOBS --> GPU
  GPU --> OL["Ollama<br/>chat + vision"]
  GPU --> CF["ComfyUI<br/>image + video"]
  GPU --> AF["Audio Foundry<br/>music + voice"]
  GPU --> TR["LoRA trainer · upscaling"]
  API -. "only when switched on" .-> NET["Declared outbound paths<br/>egress.json"]
```

<details>
<summary>How the pieces fit, in more detail</summary>

```
Browser / CLI (PyPI: guaardvark) / MCP Client (Claude Desktop, Cursor, etc.)
    | HTTP + WebSocket / stdio MCP
    v
Flask (about 100 API modules, auto-discovered) + Socket.IO
    |
    +-- AgentBrain (3-tier routing: Reflex → Instinct → Deliberation)
    |
Service Layer (many modules; plugin sidecars for heavy GPU work)
|-- Agent Executor (ReACT + 100+ registered tools + BrainState)
|-- Screen Control (See-Think-Act-Verify + live reasoning stream)
|-- RAG + Autoresearch + Entity extraction
|-- Self-Improvement (detect/fix/verify/broadcast + guardian)
|-- Generation (image/video/audio/voice/content)
|-- Swarm + Film Crew (isolated worktrees + 5-role pipeline)
|-- Servo + Vision Pipeline
|-- System Mapper / Repo intelligence (AST dependency graphs)
|-- GPU Memory Orchestrator + Plugin runner (CUDA sidecar safety)
\-- Interconnector (multi-machine sync + cluster)
    |
+---+---+---+---+---+
v   v   v   v   v   v
PostgreSQL  Redis  Ollama  Agent Display (:99, on-demand)  ComfyUI / Audio Foundry (plugins)
            Celery
```

- Many components (blueprints, tool registry, plugins) are discovered or declared at runtime; exact counts drift between releases.
- `backend/mcp/config.py` controls the MCP server's default-deny policy.

**Frontend:** React 19 · Vite · Material UI v9 · Zustand · Monaco Editor · Socket.IO<br>
**Core models and engines:** Gemma4 / Llama-family / Moondream (vision) · Z-Image / FLUX.1 / FLUX 3 Klein / Krea 2 / MOSS-Image / Qwen-Image 2.1 / SDXL · Wan 2.2 / LTX / HunyuanVideo / CogVideoX / PAN 2 / MiniMax H3 · ACE-Step / MiniMax Music 3 / Stable Audio Open / Chatterbox / Kokoro / Piper · Real-ESRGAN family + HAT · Whisper

More: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [agent mental model](docs/AGENT_MENTAL_MODEL.md).

</details>

## Roadmap

**Near term**
- A hand-editable timeline in the video editor: drag to reorder, a transition per cut, and text overlays in the plan.
- Every pipeline starting its own services (music video, Film Crew, images, audio), the way video renders already start ComfyUI.
- Memory and context budgets sized to the model, and semantic memory recall with embeddings.
- Outreach posting on X, verified end to end.
- Sending a song from Audio Studio straight to the Music Video page.

**Longer term**
- A cluster dashboard for multi-machine setups: fleet, routing and live node state.
- AST-level code tools for JavaScript and TypeScript.
- Singing voice cloning with consent and watermarking.

**Not on the roadmap:** cloud-by-default or a SaaS-hosted primary experience. Local-first is the product.

## FAQ

**Does Guaardvark send my data anywhere?**
No, not unless you turn something on. Models run locally, and every outbound path (model downloads, web search, posting, the Discord bot, a remote Ollama) is declared in [`egress.json`](scripts/inbound_guard/egress.json) and stays off until a setting or a person starts it. That includes the optional install counter, which sends only a random id, the version, the OS family and the install kind once a day, and only after you turn it on.

**Does it work offline?**
Yes, once the models you use are downloaded. Only features that reach other services by design, such as web search, posting and the Discord bot, need a connection.

**What hardware do I need?**
Linux with one NVIDIA GPU, or an AMD Radeon card through the ROCm image (`latest-rocm`). Chat, RAG, voice and the coding swarm run CPU-only; 8–12 GB adds vector RAG, screen agents, images, upscaling, music and Wan 2.2 video (the 5B from 6 GB, the 14B image-to-video from 8 GB); a 16 GB card runs every video model except the two larger MiniMax H3 builds. Details in [docs/HARDWARE.md](docs/HARDWARE.md).

**Does it run on macOS or Windows?**
Apple Silicon is supported, with GPU features arriving through Metal; see [INSTALL.md](INSTALL.md#install-macos-apple-silicon). Windows 11 runs it on an NVIDIA card two ways, both on WSL2, the Linux system Windows 11 includes: the one-line installer in Ubuntu ([INSTALL.md](INSTALL.md#install-windows-11-through-wsl2)), or Docker Desktop with the images from Docker Hub ([INSTALL.md](INSTALL.md#alternative-docker-linux)). On Windows 11 Home with an RTX 5060 Ti 16 GB, both ran chat on Gemma 4, Z-Image Turbo pictures and Wan 2.2 5B video on the card.

**Can I use it from Claude Code, Cursor or Codex?**
Yes. Install the Claude Code plugin with the two lines in [Quick start](#quick-start), or run `guaardvark mcp install` to wire the MCP server into every agent client it finds. See [MCP server, agent skills and agent plugins](#mcp-server-agent-skills-and-agent-plugins).

**How is it different from ComfyUI or Open WebUI?**
They are excellent at one slice each. Guaardvark puts chat, RAG, agents, coding swarms and the whole media pipeline in one install that shares one GPU, and it hands off to ComfyUI with one click when you want the node graph. See [How Guaardvark compares](#how-guaardvark-compares).

**Is it free?**
Yes. Guaardvark is open source under the MIT License, and running it costs nothing beyond your own hardware and power.

---

## Get Involved

Guaardvark is open source (MIT) and built in public. Whether you want to try the bot, ship a small PR, or report what broke on your machine, here is the short path.

### 1. Join the community

| Where | What |
|-------|------|
| **[Discord](https://discord.gg/bBjYXJxRNX)** | Ask for help, show what you made, or type a picture idea in #imagine and the Guaardvark bot draws it. To run the same bot on your own server, see [`plugins/discord/`](plugins/discord/). |
| **[GitHub Issues](https://github.com/guaardvark/guaardvark/issues)** | Bugs, features and [starter tasks](https://github.com/guaardvark/guaardvark/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22) |
| **[GitHub Discussions](https://github.com/guaardvark/guaardvark/discussions)** | Questions, ideas and show-and-tell |

### 2. Run it

Use the one-line [Quick start](#quick-start) or [install by hand](#install-by-hand): Web UI → http://localhost:5173 · API → http://localhost:5000 (macOS: 5055).<br>
Details: [INSTALL.md](INSTALL.md) · [agent mental model](docs/AGENT_MENTAL_MODEL.md) · full feature list: [CAPABILITIES.md](CAPABILITIES.md)

### 3. Pick a good first issue

Starter issues carry the [`good first issue`](https://github.com/guaardvark/guaardvark/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22) label, each with acceptance criteria and a clear **out of scope** list. When none are open, the safe zones below are the best place to start.

We aim to review serious PRs within **24–48 hours**.

### 4. Safe vs high-risk contribution zones

| Safe (great first PRs) | Ask first / high risk |
|------------------------|------------------------|
| Docs, INSTALL, mental-model guides | Agent loop, servo, vision targeting |
| CLI polish & offline commands | Self-improvement auto-apply paths |
| UI copy, empty states, error messages | MCP default-deny / security policy |
| Tests for pure helpers | Core GPU fork/CUDA plugin runner |
| Bug reports with steps and logs | Production auth / credential handling |

Agent recipes, rule and lesson bundles, skills and agent instruction files are maintainer-written; to get a new behavior, open an issue describing it. Full setup, style, and PR expectations: **[CONTRIBUTING.md](CONTRIBUTING.md)**.

**Coding agents that use Guaardvark** start at [AGENTS.md](AGENTS.md) and its operating contract, [AGENT_GUIDE.md](AGENT_GUIDE.md). **Contributors**, human or agent, follow [CONTRIBUTING.md](CONTRIBUTING.md); inside the product, every AI code write goes through one verified gate, `guarded_code_service.py::apply_exact_replacement`.

### 5. Other ways to help (no code required)

- Star the repo and share a short demo (screen agent, Film Crew, or Discord `/imagine`)
- [Tell us how it ran on your hardware](https://github.com/guaardvark/guaardvark/issues/new?template=hardware_report.yml): 8 and 12 GB cards, Radeons and Macs are the ones we know least about
- Read the interface in your language and correct what sounds wrong ([how](docs/LOCALIZATION.md#correcting-a-translation))
- Report install trouble with the zip from Settings → About → Report a problem (an issue, or email support@guaardvark.com)
- Suggest workflows you wish worked out of the box

## Support the Project

If Guaardvark is useful to you, you can support its development:

- [Ko-fi](https://ko-fi.com/albenze) (zero fees!)
- [GitHub Sponsors](https://github.com/sponsors/guaardvark)
- [PayPal](https://paypal.me/albenze)

Star the repo if you find it interesting; it helps others find it.

Questions, install trouble, or feedback: **support@guaardvark.com**. Press, partnerships, and business: **info@guaardvark.com**.

---

## License

[MIT License](LICENSE) — Copyright (c) 2025-2026 Dean Albenze

"Guaardvark"™ and the Guaardvark logo are trademarks of Dean Albenze. The MIT License covers the code, not the name; see [TRADEMARK.md](TRADEMARK.md) for what you may do with the name without asking.

<!-- mcp-name: io.github.guaardvark/guaardvark -->
