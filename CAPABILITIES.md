# Guaardvark — Full Capabilities List

**See the [VERSION](VERSION) file for the current release** · [guaardvark.com](https://guaardvark.com)

This document is the comprehensive reference of everything Guaardvark can do (models, tools, plugins, surfaces, internals). For the marketing overview and quick start, see [README.md](README.md).

---

## Table of Contents

- [AI Chat & Conversation](#ai-chat--conversation)
- [AgentBrain — Three-Tier Routing](#agentbrain--three-tier-routing)
- [RAG & Document Intelligence](#rag--document-intelligence)
- [Overnight research (RAG + code + Auto Improve)](#overnight-research-rag--code--auto-improve)
- [Self-Improvement Engine](#self-improvement-engine)
- [Lesson Pearls & Memory](#lesson-pearls--memory)
- [Autonomous Screen Agents](#autonomous-screen-agents)
- [Agent & Code Tools](#agent--code-tools)
- [MCP Integration](#mcp-integration)
- [Image & Video Generation](#image--video-generation)
- [Audio Studio (Audio Foundry)](#audio-studio-audio-foundry)
- [Video Editor](#video-editor)
- [Outreach System](#outreach-system)
- [Social Accounts and Posts](#social-accounts-and-posts)
- [Swarm Orchestrator & Film Crew](#swarm-orchestrator--film-crew)
- [GPU Image & Video Upscaling](#gpu-image--video-upscaling)
- [Content Generation Pipelines](#content-generation-pipelines)
- [Voice Interface](#voice-interface)
- [File & Document Management](#file--document-management)
- [Dashboard & Monitoring](#dashboard--monitoring)
- [Settings & Configuration](#settings--configuration)
- [Android App](#android-app)
- [Multi-Machine Interconnector](#multi-machine-interconnector)
- [WordPress Integration](#wordpress-integration)
- [Automation Tools](#automation-tools)
- [CLI (guaardvark)](#cli-guaardvark)
- [Plugin System](#plugin-system)
- [System Architecture](#system-architecture)
- [Startup & Operations](#startup--operations)

---

## AI Chat & Conversation

Guaardvark's chat system is the primary interface for interacting with your AI. Two pipelines handle different use cases.

### Core Chat
- **Streaming responses** via Socket.IO — tokens appear in real-time as the model generates
- **Conversational fast-path** — pure social openers (greetings, thanks, affirmations) route to Tier 2 with `skip_tools` for a real LLM response with persona + memory (no hardcoded greeting pools)
- **Intent routing** — automatically detects whether a message needs RAG retrieval, tool use, or a direct conversational response
- **Per-project sessions** — chat context is isolated by project; switching projects gives you a clean context with that project's documents
- **Session persistence** — conversation history persists across page reloads and browser sessions; sessions also have a `mode` field stored server-side
- **What an answer read** — a reply that used your documents names them underneath; press one for the passages it was given, their section or page, and their relevance and similarity scores
- **System prompts (Rules)** — customizable system prompts that shape AI behavior, manageable via the Rules page
- **Multi-model support** — switch between any Ollama model at runtime without restarting

### Agent Mode (`/agent` and `/chat`)
- **Modal session toggle** — type `/agent` to flip the session into screen-control mode (every message becomes a screen-control task); `/chat` (or `/exit`) flips back
- **Sticky** — the mode lives on the session, not the message — survives reloads
- **Visible cue** — agent-mode sessions show an orange chip above the chat input
- **Speak AND act** — agent-mode messages still route through the chat LLM, so the model narrates briefly, calls `agent_task_execute`, and summarizes the result

### Plan Mode (`/plan`)
- **Look first, then act** — with plan mode on, a request is researched with read-only tools; a question is answered, and anything that would change something comes back as a plan card (goal, steps, checks, risks, questions)
- **Approval** — Approve (asks before each action), Approve and allow these actions, Keep planning, Edit, Reject
- **Step by step** — approved steps run one at a time with live status; a failed step pauses with Retry, Skip, Replan or Stop
- **Measured per model** — offered on a chat model only once it passes the plan-mode test (`scripts/eval_plan_mode.py`, recorded in `model_capability_data.PLAN_MODE_MEASURED`); below the line the toggle is off and shows the model's score
- **Where** — the plan tile in the chat box's feature grid, `/plan`, Settings → Chat (start new chats in plan mode), and the CLI (`/plan`); `/orchestrate` runs the multi-agent orchestrator

### Per-Iteration Thinking Display
- **Live reasoning trail** — for screen-control tasks, the agent loop's per-step thinking streams into the chat as it happens (no more 30+ second blackouts followed by a single "completed" line)
- **What you see** — each iteration shows action label + full reasoning ("Step 8 — click: I see the address bar and want to clear it…")
- **Pivots and stuck-loop signals** also stream — when the loop forces a wait after a repeated failure, that decision is visible
- **Persists in history** — the trail stays in the message after streaming completes, so you can scroll back and audit the run

### Model Management
- **Default model by hardware** — a fresh install pulls `gemma4:12b` when the GPU has 12 GB (or an Apple silicon Mac has 16 GB), `qwen3.5:4b` otherwise and `qwen3.5:2b` at 5 GB of RAM or less (`hardware_policy.model_tier`, with the measurements behind it)
- **Runtime model switching** — change the active LLM through Settings; the old model is unloaded from VRAM before the new one loads (prevents OOM)
- **Embedding model switching** — swap embedding models via dropdown; triggers re-indexing confirmation since vector spaces are incompatible across models
- **Live health detection** — dashboard probes Ollama on every request to show actual model availability (not a stale startup flag)
- **KV cache optimization** — `num_keep: -1` locks the system prompt prefix in Ollama's KV cache, making follow-up turns faster
- **GPU VRAM monitoring** — real-time VRAM usage bar with loaded model indicators in Settings

---

## AgentBrain — Three-Tier Routing

A neural router that decides how much work a message deserves before any tools fire. Saves seconds per turn on simple questions and unlocks deeper deliberation when it's warranted.

### The Three Tiers

| Tier | Name | Latency | LLM Calls | When It Fires |
|------|------|---------|-----------|---------------|
| 1 | **Reflex** | <100ms | 0 | Deterministic tool actions only (media commands, exact-match recipes) |
| 2 | **Instinct** | 1–3s | 1 | Social chat (real LLM, skip_tools) and most requests — single LLM call |
| 3 | **Deliberation** | 5–30s | 3–10 | Multi-step reasoning (full ReACT loop) |

### Routing Signals
- Pre-computed reflex table for deterministic tool actions (not social chat)
- Conversational classifier filters out small-talk before tools get loaded
- Semantic tool selection picks the right ≤15 tools for the message
- Screen-active flag gates desktop/agent tools so they only appear when relevant

### Gemma4 Direct Path
- When the active model is Gemma4 (native vision + tool use) AND the agent screen is active, the brain skips ReACT bloat and sends Gemma4 a minimal prompt with a screenshot + the task
- Gemma4 returns JSON action steps directly; the loop executes them
- For chat without screen actions, Gemma4 responds normally

### Configuration
- Toggle via `AGENT_BRAIN_ENABLED` in `backend/config.py`
- Falls back gracefully to the legacy UnifiedChatEngine path if brain state isn't ready

---

## RAG & Document Intelligence

Retrieval-Augmented Generation grounds chat responses in your actual documents.

### Retrieval Pipeline
- **Hybrid search** — Postgres full-text keyword matching + vector semantic search, combined for best results
- **Per-project indexes** — each project maintains its own vector store; global index for unassigned documents
- **Content-aware chunking** — code files use AST-informed strategies; prose uses semantic splitting
- **Entity extraction** — automatic identification of entities (people, orgs, concepts) and their relationships
- **Metadata indexing** — file metadata (type, size, language, framework) stored alongside content for filtered retrieval

### Embedding Models
- **Multiple model support** — switch between lightweight (embeddinggemma 300M) and high-quality (mxbai-embed-large, bge-m3, snowflake-arctic-embed) models
- **Full-precision option** — BF16 embeddings available for maximum quality
- **Query-time embedding** — every RAG search query is embedded with the same model for consistent vector space matching

### Indexing
- **Automatic on upload** — files are indexed when uploaded through the UI or API
- **Bulk indexing** — "Index All" button processes the entire document library
- **Code-specific indexing** — detects programming languages, extracts imports/classes/functions, chunks by logical boundaries
- **GPU-accelerated indexing** — optional GPU Embedding plugin offloads embedding generation to CUDA with CPU fallback
- **Progress tracking** — real-time progress bar during indexing operations via Socket.IO

---

## Overnight research (RAG + code + Auto Improve)

One director, three hands, one morning report. Default mode is **unified**.

### Hands
1. **Retrieval (RAG Autoresearch)** — two-fidelity eval (retrieval screen → judge subset → full confirmation), TPE-lite then LLM then random, keep bar `0.05` or retrieval-up-without-drop. Candidates activate only after run-end A/B.
2. **Code-tuning** — swarm arms in isolated worktrees. Fitness is the RAG eval harness plus pytest (preserve-and-extend). Keeps become PendingFixes. **Never auto-merges to main.** Requires Auto Improve enabled and codebase unlocked; skipped (not a failed night) if swarm is down or the lock is on.
3. **Auto Improve** — analysis-only pytest snapshot at diagnose. Apply is never invoked by the director.

### Allocation
If query-time params have not plateaued: ~70% wall-clock RAG, 30% code. If plateaued: 30/70. Code half skipped with a reason when lock/SI/swarm block it.

### Surfaces
- Autoresearch page: Unified / Retrieval / Code, Stop, eval-pair regenerate, promotions, code-keep PendingFixes, ledger TSV
- Dashboard Play starts a bounded unified run
- Beat: at most one unified run per night inside `autoresearch_nightly_window` (opt-in)
- Runs on a worker of its own, started when a run is queued and stopped about two minutes after it ends, so chat, indexing and generation never wait behind a run; its model calls wait while a render or training job holds the GPU

---

## Self-Improvement Engine

Guaardvark can autonomously test itself, find bugs, and fix them.

### Three Modes
1. **Scheduled** — periodic test suite runs (configurable interval) with automatic fix attempts
2. **Reactive** — error tracking with threshold-based self-healing (N errors in M minutes triggers a fix)
3. **Directed** — user-submitted improvement tasks dispatched to the code agent

### How It Works
1. Runs `pytest` on configured test files
2. Parses `FAILED` lines from output (with fallback regex for edge cases)
3. Sends a code agent to read the test and the source and propose a fix; a System Map finding goes with the map's brief on it: the code it names, its callers, the commit that explains it, its tests
4. Tries the fix in a scratch copy of the checkout: the changed modules import, the covering tests pass, the map no longer reports the finding, and no route or function in use is gone
5. Returns a fix that fails to the agent with the reason, up to three tries; only one that holds, or that nothing can check, waits for your review
6. Keeps what each run concluded beside the finding, which is not looked into again until its files change
7. Records all runs and shares staged fixes with other machines via Interconnector

### Safety
- **Codebase lock** — toggle in Settings prevents self-improvement from modifying any files
- **Return code verification** — checks pytest exit code, not just parsed failures
- **Run history** — all runs recorded in database with status, duration, changes made, and test results
- **Pending fixes queue** — proposed changes can require user approval before applying

### Self-Analysis and Self-Edits
- **Questions about its own code** — "how does X work in you", "where do you handle Y" start from the System Map: the likely files, the functions read by name, their callers, routes and tests; every `file:line` in the answer is checked against the file
- **Self-edits** — planned first; a restore point of the touched files (`backups/self_edits/<id>/`), an exact write, then a syntax check (Python, JSON, JS/JSX), an import check and the tests that cover the files, undone automatically when one fails
- **Revert** — on the chat card and in the Self-improvement page's list of changes Guaardvark made to itself; `/api/self-edits`
- **Never quietly reaching outside** — a self-edit that names an outside host, imports a hosted AI client, turns off TLS checks or opens a raw socket shows an approval card every time, even inside an approved plan

### Live Progress
- **Socket.IO events** at each stage: `starting`, `testing`, `analyzed`, `fixing`, `complete`, `error`
- **Dashboard card** shows real-time progress bar with color-coded stages
- **Run button** disabled while a check is in progress

---

## Lesson Pearls & Memory

A user-curated memory system that captures successful agent runs and makes them available in future sessions.

### Begin / End Lesson
- **Bracket a successful run** — slash commands or buttons mark the start and end of a teachable sequence
- **Distiller** — at End Lesson, an LLM summarizes what happened into a single durable lesson
- **Learns from what you asked** — each step is written from your request on a thumbs-up turn; a thumbs-down becomes an "Avoid" step, advice you type ("next time, press End") becomes a "Remember" step, and clicks, keys and scrolls you make on the Agent Screen during the lesson are recorded as steps
- **Pictures in screen tasks** — attach a picture to a screen request ("click the icon that looks like this") and the agent reads it before the first step; the step trail shows how it was read
- **Saved as AgentMemory** — lessons of type `lesson_summary` get loaded into the system prompt next session
- **Editable rows** — fix or remove a misperceived lesson without re-recording

### Vision-Actionable Knowledge (LEARNING_PRINCIPLES.md)
- **Stored knowledge describes WHAT to look for**, not where it sits (no pixel coordinates)
- **Short labels for the servo** (≤4 words), rich context for the brain
- **Recipes, lessons, traces, memories** all bound by the same contract

### Memory Surfaces
- **MEMORY_BLOCK** — recent memories substituted into the system prompt at decision time
- **Memory Management Section** in Settings — browse, edit, delete saved memories
- **Live recall** — when a memory matches the current context, the LLM can quote it directly

---

## Autonomous Screen Agents

Guaardvark drives a real Ubuntu desktop on a virtual display — clicking, typing, scrolling, and reading the screen like a human user. Used for outreach, file management, web research, and anything the model can't accomplish via API alone.

### Virtual Display
- **Xvfb on `:99`** — 1024×1024 headless X server, isolated from the user's real session
- **Full XFCE desktop** — `xfce4-session` running via `dbus-run-session` with a scrubbed environment; standard Applications menu, desktop icons, taskbar, file manager (Thunar). Vision models recognize it instantly because it looks like any other Ubuntu desktop
- **VNC viewer** — x11vnc on port 5999 (password-protected) lets the user watch the agent live, embedded in the frontend as a draggable card
- **Isolated XDG dirs** — agent's `~/.agent_desktop/`, dedicated `XDG_CONFIG_HOME`, dedicated `XDG_RUNTIME_DIR`. The user's real desktop and configs are invisible to the agent

### See-Think-Act-Verify Loop
- **SEE** — screen capture (mss) + optional DOM extraction (Firefox CDP/BiDi)
- **THINK** — Gemma4 (or other unified VLM) decides the next action, returning JSON with `action`, `target_description`, `text/keys`, `reasoning`, and `success_proof`
- **ACT** — execute via the servo (vision-targeted click) or direct (type/hotkey/scroll)
- **VERIFY** — post-action screenshot delta; failed steps flag the LLM that the attempt didn't change the screen
- **Recipes** — known-good action sequences in `data/agent/recipes.json` execute deterministically before the loop is ever invoked, with optional `preconditions` (visibility checks) that skip recipes when their UI isn't on screen
- **Strategy cooldowns** — repeated failures on the same action class force the loop to wait and re-observe before retrying

### Servo Controller
- **Vision-targeted clicking** — the servo asks the vision model "where is X on this screen?" and clicks the returned coordinates
- **Visibility guard** — pre-click "do you actually see this?" check rejects hallucinated targets before the cursor moves
- **Per-model calibration** — `MODEL_VISION_CONFIGS` in `servo_knowledge_store.py` maps each chat model to its preferred eyes (gemma4 native, moondream for text-only) and any scale-factor calibration learned over time
- **Failure capture** — exhausted click attempts save the screenshot + corrections log to `data/training/failures/` for offline review

### Training Data Capture
- **Every click recorded** to `data/training/knowledge/servo_archive.jsonl` — target description, raw coords, scaled coords, actual click position, success/failure, model, attempt #, time taken
- **Self-improvement engine** reads the archive to refine calibration
- **Optional Comments/Vision Trainer pages** — interactive practice modes that keep the servo clicking long after a normal task would have stopped

### Agent Tools
- `agent_task_execute` — full natural-language screen task (drives the full SEE-THINK-ACT loop)
- `agent_screen_capture` — single screenshot of the virtual display
- `agent_mode_start` / `agent_mode_stop` — open/close the session (internal; the LLM should call `agent_task_execute` directly)

---

## Agent & Code Tools

A ReACT-loop agent that can autonomously work with code and the system.

### Agent Capabilities
- **Read files** — examine any file in the project
- **Edit code** — precise text replacement with verification
- **List files** — explore directory structure (configurable depth up to 5 levels)
- **Execute code** — run Python/shell commands and inspect output
- **Web search** — search the internet for information
- **Browser automation** — navigate websites, fill forms, take screenshots (via Playwright, separate from the screen-control agent)

### Safety Features
- **Circuit breaker** — after 2 consecutive failures, a tool is temporarily blocked
- **Duplicate detection** — hash-based detection prevents the agent from making identical tool calls
- **Fallback suggestions** — when a tool fails, the system suggests alternative approaches
- **Iteration limits** — configurable maximum iterations per agent run
- **Tool approval gates** — dangerous tools (file write, shell exec) can require human approval per call
- **No network for model-run code** — `execute_python` and `execute_javascript` run inside a bubblewrap network namespace on Linux, or not at all where none can be made, unless Web access and its "+ Code it runs" option are both on in Settings → Chat (Web access off or the kill switch turns the option off too)
- **Web requests only where the chat points** — `fetch_url`, `analyze_website`, `browser_navigate` and a URL in a `web_search` query go only to hosts named in the chat, in an approved plan, or in a search's results in that chat

### Code Editor Page
- **Monaco Editor** — VS Code-quality editing in the browser with syntax highlighting for 50+ languages
- **Multi-file tabs** — open and edit multiple files simultaneously
- **File tree** — browse project structure in a sidebar
- **AI assistant pane** — chat with the agent about the open file

### Uncle Claude Escalation
- When the local model is stuck, Guaardvark can escalate to the Anthropic API (Claude) for a second opinion
- Token budget tracked and surfaced in the Dashboard's Family card
- Toggleable per-session; never auto-fires without configuration

---

## MCP Integration

Guaardvark speaks Model Context Protocol — both as a server (exposing its tools to external clients) and as a client (calling tools from external MCP servers).

### MCP Server
- **Stdio + streamable HTTP transports** — `guaardvark mcp serve` (stdio, what clients spawn) or `guaardvark mcp serve --http` (loopback-only by default; no auth yet)
- **One-command client setup** — `guaardvark mcp install` writes the server entry into the configs of detected clients (Claude Code, Codex, Cursor, Grok, Antigravity, opencode, Claude Desktop, Zed, Gemini); any other client can launch `guaardvark mcp serve`; `guaardvark mcp doctor` self-tests the server and flags stale client configs
- **Native tools exposed under the default-deny policy** — RAG, code intelligence, file management, image/video/music-video generation, songs and speech (`generate_music`, `generate_speech`), memory, web; `guaardvark mcp list-tools` prints the live list and how many of the registered tools it exposes
- **Read-only output resources** — generated media and documents under `data/outputs/` served as `guaardvark://outputs/...` (paged listing; chat exports, screenshots, consent records and training work are not served)
- **API key** — for the backend of its own checkout the server sends the key in that checkout's `.env`, read on every call, so a key created or replaced in Settings → Access works without restarting the client; for a backend named by `GUAARDVARK_URL` it sends `GUAARDVARK_API_KEY` from its environment
- **Verified end-to-end** — smoke tests drive a real initialize/tools-list handshake over stdio

### MCP Client
- **`mcp_connect` tool** — register external MCP servers at runtime
- **`mcp_execute` tool** — call any tool on a connected server
- **Live inventory** — connected-server tools surface in the chat LLM's tool list so it can pick them by name without going through `mcp_execute`
- **State sync** — `mcp_get_state`, `mcp_disconnect`, etc. for managing connections

---

## Image & Video Generation

### Image Generation
- **Nine model families** — Z-Image, Krea 2, FLUX.1, FLUX 3 Klein, MOSS-Image, Qwen-Image 2.1, SDXL, Sana Sprint and Stable Diffusion 1.5, through Diffusers or ComfyUI per family
- **Batch generation** — queue multiple prompts with different parameters
- **Auto-registration** — generated images are automatically added to the Documents/Files system under `/Images/`
- **Celery background processing** — generation runs as async jobs with progress tracking
- **Image library** — dedicated page with thumbnail grid, lightbox preview, keyboard navigation, batch operations
- **Image model management** — ImageModelsModal installs models and adds checkpoints or LoRAs from a Hugging Face URL
- **Inline images in chat** — when the chat generates an image, it appears inline and persists in history with the assistant message
- **Infographic page** — picks Krea 2 Turbo, then MOSS-Image, then Z-Image Turbo, whichever is installed first; Qwen-Image 2.1 is offered and labelled non-commercial

### Image Edit
- **New scene, same face** — keeps the face from up to three photos and puts the person in a scene you describe (PuLID-FLUX, with a FLUX.1 Kontext restage as an option); each photo gets a face check and a consent step, and the result gets a measured likeness score
- **One face in a group** — renders the scene, numbers its faces, and puts the person on the one you pick
- **Edit the photo** — changes by instruction and keeps the rest (Qwen-Image-Edit, FLUX.1 Kontext, MOSS-Image Edit LoRA)
- **Expand** — extends the picture past its edges, by pixels or by percent per side, and fills the new area so lines and bodies carry on past the photo, whose own pixels are kept; the new size shows before it runs
- **Crop** — free, in a common shape or at an exact pixel size, cut from the full-size photo with no model
- **Rotate and flip** — from the full-size photo, with no model
- **One picture through every tool** — each result becomes the picture in the middle; undo and redo, compare with what it was made from, and save back over a library file or beside it
- **Remove background** — BiRefNet or u2net, with a transparent result
- **Seeds** — photo edits take a seed, so a result can be repeated

### Image to 3D
- **One picture, one textured 3D model** — TRELLIS.2 cuts the subject out, builds its full shape and bakes a 4096 px PBR texture into a .glb, in about two minutes on a 16 GB card
- **From an upload, the Media Library or a Cast sample** — approved Cast samples are picked on the member's page with Make 3D model
- **Viewer** — orbit, zoom, front/side/back, clay and turntable in the Studio's 3D tab; downloads of the textured and vertex-colour GLBs
- **Moves for figures** — Add moves gives a model of a standing person or robot a 52-bone skeleton (SkinTokens, MIT) and 17 animations fitted to its build, played in the viewer and kept in a second .glb; the walk, run and dance moves come from Quaternius' Universal Animation Library (CC0)
- **Chat and MCP** — the `generate_3d_model` tool and `/3d` in chat

### Video Generation

Full video generation pipeline running locally via ComfyUI with multiple model backends.

#### Supported Models
- **Wan 2.2 TI2V-5B** (default) — single 5B text+image-to-video model built for 16GB cards; native ~1280×704 @ 24fps without MoE offload
- **Wan2.2 14B MoE** — state-of-the-art text-to-video using GGUF-quantized weights. Two-pass generation: HighNoise pass for the first half of steps, LowNoise pass for the second half
- **Wan2.2 14B I2V MoE** — image-to-video MoE variant for cinematic start-frame animation
- **CogVideoX 5B** — THUDM text-to-video (ComfyUI or offline Diffusers fallback)
- **CogVideoX 5B I2V** — image-to-video variant that animates a still image with text-guided motion
- **LTX-2.3 Distilled FP8** — Lightricks LTX-2.3 for longer clips (~10s) on 16GB Ada; requires ComfyUI
- **LTX-2.5 Distilled Int8** — Lightricks LTX-2.5 distilled (Gemma 4 + two-stage upsample) for ~10s clips on 16GB Ada; gated Hugging Face accept + ComfyUI ≥ 0.32.0; local weights only (no Partner Nodes / LTX Desktop)
- **HunyuanVideo 13B T2V / I2V** (GGUF Q5) — Tencent HunyuanVideo, 24fps, ~3s clips, LLaVA encoder on CPU on 16GB cards
- **MiniMax H3** (pruned Int8, 16GB; unpruned Int8 and BF16 rungs for 24GB and 48GB cards) — omni-modal: picture and native 32 kHz stereo audio in one pass (dialogue in 11 languages with lip sync, ambience, score), 24fps, 3–15s. Modes: text, first frame, last frame, first+last frame, and image or audio anchors at any frame. Speed profiles through the vendor's distilled LoRAs (8-step, 4-step at 768p). Ten style embeddings. Prompts are compiled into the model's structured format by `backend/services/h3_prompt_compiler.py`. Community license with territory terms shown in the Video Models modal.
- **MiniMax H3 Reference** — the same model's reference build: up to 9 images, 3 clips and 3 audio files lock identity, motion, camera and voice, or edit and continue a clip; shares the encoder, VAEs and embeddings.
- **PAN 2** (Int8 for RTX 30/40, NVFP4 for RTX 50; 16GB) — IFM's 29B world model for text-to-video and image-to-video, 1248×704 @ 24fps, ~5s clips, motion that follows the prompt beat by beat. Prompts are compiled into its structured JSON caption by `backend/services/pan2_prompt_compiler.py`. Apache 2.0.

#### Generation Modes
- **Text-to-Video** — describe a scene in natural language and generate video from scratch
- **Image-to-Video** — upload a reference image and animate it with motion direction prompts
- **First + last frame, audio anchors, references** — on models that declare them (MiniMax H3): an end frame the clip lands on, a TTS line or song slice the model performs from a chosen frame, and reference images, clips and audio on the reference build. Every model declares its capabilities in `backend/services/video_model_registry.py`; the Video Generator, the chat tool `generate_video`, Film Crew and the music video pipeline read them instead of assuming a family.
- **Batch generation** — queue multiple prompts via an in-process worker (one batch at a time; stage-level progress over WebSocket + HTTP poll)

#### Quality Tiers (Post-Processing)
- **Draft** — raw model output, fastest turnaround
- **Standard** — 2x FPS frame interpolation via RIFE 4.9 (e.g., 16 FPS to 32 FPS) for smoother motion
- **Cinema** — 2x FPS interpolation + 2x spatial upscaling via Real-ESRGAN for maximum quality output

#### Frame Interpolation (RIFE 4.9)
- Doubles or quadruples the frame rate of generated video using optical flow
- Integrated directly into the ComfyUI workflow as a post-processing node
- Configurable multiplier: 2x (double FPS) or 4x (quadruple FPS)

#### Prompt Enhancement
- Automatically enriches user prompts with quality and style descriptors before generation
- Five styles available: **Cinematic** (film grain, shallow DOF, color grading), **Realistic** (photorealistic, 8K detail), **Artistic** (painterly, vivid colors), **Anime** (cel shaded, dynamic poses), **None** (raw prompt)
- Style-specific negative prompts target technical defects without content restrictions
- No LLM calls required — pure string concatenation for instant enhancement

#### Video UI
- **Preset-driven interface** — quality presets (Fast at the model's step floor / Standard / High / Maximum), duration presets, motion presets, and aspect ratio presets
- **Real-time progress** — live progress bar with percentage and step count during generation
- **Video gallery** — browse, preview, rename, download, and delete generated videos
- **Advanced Editor** — one-click launch to ComfyUI's full node-based workflow editor, themed with the Guaardvark color scheme
- **Batch queue** — queue / cancel / interrupt running jobs

#### Model Management (VideoModelsModal)
- Browse all available video models with installed/available status
- Download models from HuggingFace with real-time progress bars showing speed (MB/s), downloaded/total size
- Models include: Wan2.2 GGUF checkpoints (HighNoise + LowNoise), Wan VAE, CogVideoX weights, RIFE 4.9, Real-ESRGAN 2x
- Accessible from the Video Generator page and Settings page

---

## Audio Studio (Audio Foundry)

Local audio generation for voiceover, music, ambience, and effects. Shipped as the `audio_foundry` plugin.

### Voiceover
- **Chatterbox** — expressive neural TTS with style/emotion control
- **Kokoro-82M** — fast, light TTS with 53 built-in voices in nine languages (American and British English, Spanish, French, Hindi, Italian, Brazilian Portuguese, Japanese, Mandarin Chinese); narrates on the CPU when there is no NVIDIA GPU
- **Piper** — local neural TTS fallback for environments where the heavier engines aren't appropriate
- **Streaming output** — audio chunks stream to the browser as the engine produces them
- **Speech in chat** — "say this out loud" makes `generate_speech` speak the line and plays it in the reply (music stays on the Audio Studio page)

### Music Generation
- **ACE-Step v1 (3.5B)** — full-song generation with vocals; runs locally on GPU
- **Tag chips** — pick genre, mood and instruments; the wand by the style box turns them and plain English into tags you can read and edit before composing
- **ACE-Step 1.5** (optional install) — a style that describes a sound, and your lyrics, go to the model as typed, so the same text and seed give the same song; Polish, on by default, fills in tempo, key, meter, language and length without changing your words, and turns a style that names a song, a film or an artist, or asks for something, into a description of its sound that you read and edit before composing, and under Advanced Settings ACE-Step's own planner can rewrite the song into an arrangement you edit before it composes
- **MiniMax Music 3** (optional install, through ComfyUI) — songs with vocals from a caption and tagged lyrics, up to about 5 minutes

### Sound Effects / Ambience
- **Stable Audio Open** — generate sound effects and ambience tracks via diffusion
- **Negative prompts** supported for filtering out unwanted sonic textures
- **Guidance scale + steps** configurable per generation

### Dual-Venv Architecture
- **`venv-music/`** — torch-sensitive ML packages live in an isolated env so the main backend isn't dragged through every torch upgrade
- **Daemon mode** — the audio engine runs as a long-lived daemon; the backend talks to it over HTTP/socket so model load happens once
- **OOM-safe** — model unload/swap is explicit, no silent CPU fallback

### Audio Library
- **DocumentsPage audio player** — preview, rename, organize generated audio files alongside everything else
- **Filename uniqueness** — migration 005 ensures generated audio doesn't collide with imports

---

## Video Editor

Long takes and cuts on one page (`/video-editor`; `/long-take` opens the same page). A take is built clip by clip; the Library, Cut and Captions cards turn clips into a finished video.

### Workflow
- **Clips and song** — on the Cut card, add a take's ready clips with one button, click or drag videos and a song from the Library card, or drop files from your computer; trim any clip by hand
- **Arrange for me** — clips are scanned for the ranges worth keeping, the song for beats and loudness, and a vision model reads sampled frames from each clip (cached) to arrange the cut; a hand trim limits what it may use
- **Style Recipes** — Default, Grunge, Dark, Cinematic and Music Video; each biases the Art Director and limits its filters and transitions
- **Director's Notes** — per clip: subject, energy, palette, motion and mood, a filter from the catalog, or a fresh analysis. Energy, motion and mood place a clip on the louder or quieter parts of the song; the next clip keeps the palette and changes the subject where it can
- **Filters and transitions** — Color, Motion, Stylize and Glitch filters; hard cut, cross dissolve, dip to black, luma circle and luma wipe
- **Make the video** — writes an MLT project and an MP4, both registered in Documents; **Quick render** arranges and makes in one press, and **Open in Shotcut** takes the project on for hand edits
- **A plain cut** — without the Art Director, the same card cuts clips on the song's bar lines in a chosen style, with vertical and GIF exports of the result
- **Undo** — Ctrl+Z steps back through the last 20 changes to a cut, and Space plays or pauses a video on the page
- **Saved projects** — a project saved on the earlier editor page can be brought onto a cut with its clips, song, recipe and notes

### Film Crew
- The Production Pipeline (Film Crew) can drive the editor, dropping generated clips into a project on its own

**Linux & macOS:** `melt` renders the finished video. `./start.sh` installs it on Linux with the frei0r effects, an Install button on the Video Editor, Music Video and VarkVid pages covers a machine without it, and a melt you already have (apt, dnf, snap, flatpak, Homebrew) is found. ffmpeg is installed by the platform bootstrap. See the plugin README for setup commands.

---

## Outreach System

Supervised AI for social-media engagement. Production path: **recon → draft → human approve → dispatch** (cadence-gated). Plain words after `/outreach` in chat, or `guaardvark outreach "…"`, queue the same jobs.

### Three Phases
1. **Recon** — search for candidate posts/threads (YouTube keyword topics, Reddit subs, Discord channels, the newest posts of the Facebook groups the signed-in account is in). Outputs candidates; **never posts**
2. **Content** — LLM drafts + grades in the user's voice (a voice sheet the person keeps in `data/social_outreach/VOICE.md`, or `VOICE.<platform>.md` for one platform). Outputs `drafted` rows; **never posts**
3. **Dispatch** — after approve, Reddit, YouTube and Facebook drafts join a posting queue and are posted on their own, one at a time, through the agent's browser (or YouTube's official API for a connected channel), and Discord drafts by the Discord bot, with Redis cadence (at most 1 post per 30 min and 8 per 24 h, per platform)

### Natural language control
- GUI Chat: `/outreach reply to some posts on Reddit about ComfyUI`, `/outreach reply to posts in my Facebook groups`, `/outreach reply to the new comments on our YouTube videos`, or `/outreach <link to a post or a Facebook group>`. The drafts come back into the chat one at a time, each with the post or comment it answers. Answer in words, typed or spoken: "yes" posts it, "skip" leaves it for later, "reject" discards it, "change it to …" or "make it shorter" edits it, "stop" closes the review. A spoken "yes" waits three seconds so "stop" can cancel it. `/outreach review` goes through everything that is waiting the same way. The Approve, Reject and Post now buttons are on each card too. Name no topic and the search uses the outreach profile's keywords.
- Infographics: on the Outreach page, mark the infographics outreach may use. One is usable once a vision model has read its text back and every line asked for is on the picture. `/outreach post an infographic in my Facebook groups` (or `on r/<subreddit>`) drafts a post of your own with one attached, at most one per community a week, never the same picture twice in one place; while reviewing a Facebook reply, or a Reddit reply in a subreddit that allows images in comments, "add an infographic" attaches the best match and "without the image" takes it off. `/outreach make an infographic about <topic>` writes one from the pitch sheet, each line backed by a sentence of the sheet, and leaves it for you to mark.
- A scout adds no drafts for a platform while ten wait for review there (`GUAARDVARK_OUTREACH_REVIEW_BACKLOG`, 0 for no limit). A draft a check turns away is shown with what the check said.
- CLI: `guaardvark outreach "comment on youtube videos regarding Offline AI or ComfyUI"`
- Chat tools, offered on a message that starts with `/outreach`: `outreach_execute_intent` (find posts and draft replies), `outreach_post_draft`, approve/reject/status/queue

### Safety
- **Kill switch** — single toggle that halts all outreach activity immediately
- **Dual grader** — drafts get scored by two LLMs when available; low-scoring drafts rejected before the queue
- **Post-submit DOM verify** — Reddit and YouTube posting paths check the comment text appears in the page before recording success
- **Persona enforcement** — central `persona.draft_outreach_text`
- **UTM tagging** — every guaardvark.com link in an outbound post is tagged
- **Randomized jitter** — type and click delays vary
- **Cadence + dedup** — enforced on the approve→post path (not just unsupervised draft gates)
- **Status transitions** — approve only from `drafted`; claim `approved→processing` before send

### Surfaces
- **Outreach Review page** at `/outreach` (port from `VITE_PORT`, default 5173)
- **Activity feed** — Task-backed outreach jobs as `JobKind.OUTREACH`
- **CLI** — `guaardvark outreach status|queue|approve|<NL>`

---

## Social Accounts and Posts

Your own accounts, connected one panel per platform. This is separate from outreach and sends nothing until you approve it.

- **Connections** — Bluesky, Discord, LinkedIn, Mastodon, Telegram and YouTube
- **Posts** — wait for a person, can be edited before approval, and can be scheduled
- **YouTube comments** — an approved outreach comment can go through YouTube's official API from a connected channel, still one click per comment

---

## Swarm Orchestrator & Film Crew

Parallel AI agent execution across isolated worktrees. Each agent gets its own git branch and workspace; results merge back cleanly.

### Swarm Orchestrator
- **Isolated worktrees** — each agent works in `.swarm-worktrees/<swarm-id>/<task>/`
- **Parallel task execution** — N agents run simultaneously on independent slices of work
- **Cherry-pick integration** — successful results integrate via git cherry-pick; failed branches leave no trace
- **Deadlock detection** — circular dependencies between agents flagged before they hang the swarm
- **Local backend optional** — can run via Ollama's built-in Claude Code integration (free, offline) or via Anthropic API

### Film Crew (Production Pipeline)
Five-agent swarm for coordinated media generation:
- **Screenwriter** — generates the script + scene breakdown from a logline
- **Casting** — assigns characters to LoRAs (trained via the LoRA Trainer plugin) or stock characters
- **Cinematographer** — produces shot list with camera moves, framing, lens choices
- **Storyboard** — generates keyframe images for each shot via the image generation pipeline
- **Editor** — assembles generated clips into the final video via the Video Editor

### LoRA Trainer Plugin
- **Character / environment / prop LoRAs** trained from reference images
- **CUDA daemon** with bf16 precision (about 33 MB per LoRA, down from 93 MB in v1.0)
- **Real-torch isolation** — separate venv prevents torch version conflicts with the main backend

---

## GPU Image & Video Upscaling

Dedicated upscaling plugin for sharpening generated content to 4K/8K.

| Model | Scale | Size | Best For |
|-------|-------|------|----------|
| 4x Foolhardy Remacri (default) | 4x | 67 MB | Texture-focused upscaling |
| HAT-L SRx4 | 4x | 159 MB | Maximum quality restoration |
| RealESRGAN x4plus | 4x | 64 MB | General-purpose, photorealistic |
| RealESRGAN x2plus | 2x | 64 MB | Mild upscaling |
| RealESRGAN x4plus (Anime) | 4x | 17 MB | Anime and stylized content |
| realesr-animevideov3 | 4x | 6 MB | Video-optimized anime |
| realesr-general-x4v3 | 4x | 6 MB | Lightweight general-purpose (Real-ESRGAN Compact) |
| 4x-UltraSharp | 4x | 67 MB | Enhanced sharpness |
| 4x NMKD-Superscale | 4x | 67 MB | Advanced super-scaling |

### Models
- **Real-ESRGAN 2x / 4x** — proven anime/photo upscaler
- **Custom checkpoints** — drop-in via the model browser

### Pipeline
- **`upscaling` plugin** — runs as its own GPU service (port 8202); accepts image or video, returns upscaled output
- **spandrel + torch.compile** — fused inference for speed
- **Integrated with video pipeline** — Cinema-tier output uses the upscaler as a post-processing step
- **Standalone usage** — upscale any image or video from the Documents page

---

## Content Generation Pipelines

### Bulk Generation
- **CSV generation** — generate structured data (blog ideas, product descriptions, etc.) as downloadable CSV
- **XML generation** — structured XML output for content management systems
- **Template-based** — customizable generation templates

### File Generation
- **Multi-format** — generate documents in various formats based on prompts
- **Project-scoped** — generated content can be assigned to projects and clients

---

## Voice Interface

### Speech-to-Text
- **Whisper.cpp** — compiled from source on first startup for optimal performance
- **Real-time transcription** — stream audio from microphone, get text in real-time
- **Auto-install** — `cmake` and build tools are automatically installed if missing
- **Wake word listening** — optional, configurable wake phrase

### Text-to-Speech
- **Piper TTS** — local neural text-to-speech with multiple voice models
- **Kokoro / Chatterbox** — heavier engines available via the Audio Foundry plugin
- **Streaming output** — audio generated and streamed as the response is produced
- **Narrate button** — every assistant message gets a one-click TTS playback control

---

## File & Document Management

The Documents page provides a desktop-style file management experience.

### Desktop Metaphor
- **Folder icons** — folders appear as draggable icons on a desktop surface
- **Folder windows** — double-click to open a folder as a resizable, draggable window
- **Window states** — folded (icon), minimized (title bar), maximized (full window)
- **Snap-to-grid** — icons align to a grid when dragged
- **Z-index management** — click a window to bring it to front
- **Window arrangement** — auto-arrange icons and windows with toolbar buttons

### File Operations
- **Drag-and-drop upload** — drop files or entire folder trees; nested structures preserved
- **Upload button** — quick upload from the toolbar
- **Right-click context menu** — rename, delete, move, properties, index
- **Folder creation** — create new folders from context menu or toolbar
- **File thumbnails** — image files show thumbnail previews

### Folder Properties
- **Entity links** — assign folders to clients, projects, and websites
- **Cascading properties** — folder properties automatically apply to all contained files and subfolders
- **Tags and notes** — add metadata to folders for organization
- **Code repository toggle** — mark folders as code repos with auto-detected languages and frameworks
- **Persistent storage** — folder properties saved to database and pre-populated when reopened

### Breadcrumb Navigation
- **Path breadcrumbs** — click any segment to navigate up the folder tree
- **Root navigation** — Home button returns to desktop view

### Backup & Restore
- **Granular backup** — Data Backup (uploads/logos/training data), Code Backup, Full Backup
- **Schema-migration-aware** — restores adapt to schema diffs across versions
- **Cross-version compatible** — backups taken on one Guaardvark version restore cleanly to another

---

## Dashboard & Monitoring

The dashboard provides a live overview of system status.

### Status Cards
- **Family & Self-Improvement** — Uncle Claude status, self-improvement toggle, recent run history, token budget, live progress bar during self-checks
- **RAG Autoresearch** — experiment status, history, optimization parameters
- **Semantic Search** — quick search across all indexed documents
- **Drag-and-drop grid** — rearrange the dashboard layout to your taste

### System Health
- **Model status** — active model name and loading state shown in page headers
- **LLM ready indicator** — live Ollama probe (not a stale startup flag)
- **GPU resources** — VRAM usage bar with loaded model chips in Settings
- **Plugins page** — dedicated GPU service management page with VRAM budget bar, per-plugin controls, log viewer, and conflict detection
- **Activity / Jobs feed** — unified view of running and recent background jobs (indexing, generation, outreach, etc.)

---

## Settings & Configuration

Centralized configuration across six sections.

### System
- **Profile** — custom name and avatar image for your instance
- **Chat model** — select active LLM from installed Ollama models
- **Embedding model** — select embedding model with size indicators
- **GPU resource bar** — live VRAM monitoring
- **Model management** — VideoModelsModal, ImageModelsModal, and VoiceModelsModal for downloading models from HuggingFace with real-time progress

### A.I.
- **Enhanced Context** — toggle enhanced context features
- **Advanced RAG** — toggle advanced retrieval features
- **RAG Debug** — enable debug endpoints for retrieval inspection
- **RAG Autoresearch** — configure experiment parameters and scheduling
- **Self-Improvement** — enable/disable, run manual checks, view history
- **Codebase Protection** — lock/unlock code modification by AI

### Voice
- **Voice chat toggle** — enable/disable voice interface
- **Whisper installation** — one-click install/reinstall of Whisper.cpp
- **Voice model selection** — choose TTS voice model

### Integrations
- **Web access** — enable/disable the web, browser and address tools; "+ Code it runs" extends it to code the assistant runs
- **Interconnector** — connect, disconnect and configure multi-machine sync, with a status line in Sync
- **Pending updates banner** — shows when Interconnector has available updates

### Appearance
- **Theme selection** — six built-in themes (five dark, one light) with accent colors
- **View modes** — customize default layouts

### Maintenance
- **Cache clearing** — purge Python cache folders
- **System diagnostics** — Basic, Quick, and Full diagnostic modes
- **Test suite** — run backend tests from the UI
- **Backup/restore** — system configuration backup

---

## Android App

[Guaardvark Mobile](https://play.google.com/store/apps/details?id=com.guaardvark.mobile) drives a Guaardvark machine from an Android 8 or newer phone; the phone runs no models. It covers chat, voice, picture, video and song generation, media, documents, jobs, approvals, notifications, the live agent screen, the Code Editor, the System Map and the machine's settings. It connects over the home network, or away from home through the Remote Access plugin (Tailscale, paired by QR code, revocable per phone). [mobile/android/README.md](mobile/android/README.md) lists what is native and what opens the web UI.

---

## Multi-Machine Interconnector

Connect multiple Guaardvark instances into a coordinated family.

### Architecture
- **Master/Client model** — one master node, multiple client nodes
- **API key authentication** — secure communication between nodes
- **Approval workflows** — master can approve/deny sync requests

### Sync Capabilities
- **Code sync** — push/pull codebase changes between instances
- **Data sync** — synchronize entities (documents, projects, clients) across machines
- **Learning broadcast** — self-improvement fixes automatically shared with family members
- **Node registration** — clients register with master, reporting capabilities and status

### Cluster Foundation
- **Socket.IO chat bridge** — cross-node streaming chat (Phase 3 wired; awaits a frontend/middleware enable for full end-to-end)
- **Dependency-graph aware** — the cluster knows which nodes have which models loaded

### Management
- **Toggle from Settings** — enable/disable without opening configuration modal
- **Node status dashboard** — see all connected nodes, their status, and capabilities
- **Sync history** — track what was synced, when, and between which nodes

---

## WordPress Integration

### Content Management
- **Site management** — add and manage multiple WordPress sites
- **Content pulling** — import pages and posts from WordPress
- **Bulk generation** — generate content at scale for WordPress sites
- **Content sync** — push generated content back to WordPress

### Pages
- **WordPress Pages page** — dedicated interface for managing WordPress page content
- **WordPress Sites page** — manage site connections and credentials

---

## Automation Tools

| Tool | Backend | Description |
|------|---------|-------------|
| Browser (headless) | Playwright | Navigate, click, fill forms, screenshot, extract content — for tasks that don't need a visible screen |
| Screen agent | xdotool + mss + Gemma4 | Drives the visible `:99` desktop end-to-end; clicks, types, reads the screen with vision |
| Desktop (host) | pyautogui | Mouse, keyboard, screen capture on the host display (off by default for security) |
| MCP | Protocol | Connect to any MCP-compatible tool server |

```bash
GUAARDVARK_BROWSER_AUTOMATION=true
GUAARDVARK_DESKTOP_AUTOMATION=true   # Off by default (security)
GUAARDVARK_MCP_ENABLED=true
GUAARDVARK_AGENT_DISPLAY=99          # Override virtual display number
GUAARDVARK_AGENT_BROWSER=firefox     # Override agent's browser
```

Running a tool directly (`/api/tools/execute`) and the automation routes
(`/api/automation/*`) answer only the Guaardvark machine itself, or a client
that sends this install's API key (`GUAARDVARK_API_KEY`) in the `X-API-Key`
header. A browser on another device is signed in once the key is entered in
Settings → Access (an HttpOnly cookie; the browser does not keep the key);
the key is created there on the Guaardvark machine, or by `./start-docker.sh`
under Docker. `GUAARDVARK_PROTECT_TOOL_ENDPOINTS=false`
opens these routes to every device that can reach the backend.

---

## CLI (guaardvark)

Full platform access from the terminal. Command is `guaardvark`.

### Installation
```bash
cd cli && pip install -e .
guaardvark setup
```

### Commands
```bash
guaardvark                          # Interactive REPL
guaardvark status                   # System dashboard
guaardvark chat "explain this codebase"
guaardvark search "query"
guaardvark files upload report.pdf
guaardvark plugins list|start|stop
guaardvark gpu status|release
guaardvark mcp install --client cursor
guaardvark audio tts "hello"
guaardvark swarm run "fix the tests"
guaardvark lessons begin
guaardvark completion zsh
guaardvark doctor --cli
```

### REPL
- Theme-aware prompt (`/theme`, including `day` and `auto`); compact banner on short terminals
- Tab completion with or without `/`; `/help [query]`; “Did you mean…?”
- `/imagine` inline preview (Kitty / iTerm / chafa); `/voice` local playback; `/agent shot`
- Config: `~/.guaardvark/cli.json` (legacy `~/.llx/config.json` still read)

### Quality Roadmap (v2.5.3)
- **JSON output** — `doctor`, `jobs watch`, `mcp install`, `mcp doctor`, `analyze`, `init`, `setup`, `start`, `stop`, `mcp config`, `mcp list-tools` and `launch --config` / `launch --full` take `--json` (or the global `guaardvark --json`) and print one `{status, data}` document; a failure prints `{status: "error", error: {code, message}}` and exits non-zero
- **Quality gates** — every release runs the CLI against a fixture suite before publishing
- **Cross-platform PATH handling** — wrapper scripts work on macOS, Linux, WSL

---

## Plugin System

Plugin-based GPU service management with live monitoring and conflict detection.

### Architecture
Each plugin lives in `plugins/<name>/` with a `plugin.json` manifest declaring its service type, port, VRAM estimate, health endpoints, and configuration. Plugins are loaded automatically at startup.

**Manifest vs. runtime state separation:** `plugin.json` is a static manifest — same bytes on every machine. Live runtime state (`enabled`, `auto_start`, per-machine config) lives in `data/plugin_state.json` (gitignored). Toggling a plugin from the `/plugins` UI writes only to the runtime state file; the manifest is never mutated at runtime.

### Available Plugins

| Plugin | Port | Purpose |
|---|---|---|
| **Ollama** | 11434 | Local LLM and embedding inference (chat, RAG, agents) |
| **ComfyUI** | 8188 | Image + video generation (Wan2.2, CogVideoX, LTX-2.3, LTX-2.5, HunyuanVideo, PAN 2, MiniMax H3; Qwen-Image 2.1, MOSS-Image, FLUX 3 Klein, H3 Stills; RIFE, Real-ESRGAN) |
| **Audio Foundry** | 8206 | Voiceover (Chatterbox / Kokoro / Piper), music (ACE-Step), SFX/ambience (Stable Audio Open). Dual-venv with torch isolation |
| **Upscaling** | 8202 | GPU image/video upscaling via spandrel + torch.compile |
| **Vision Pipeline** | 8201 | Real-time scene narration, camera feed, video chat input |
| **Swarm** | 8210 | Parallel agent orchestration in isolated worktrees |
| **LoRA Trainer** | — | Train character/environment/prop LoRAs for the Film Crew (CUDA, bf16); runs as a training job, not a server |
| **Discord Bot** | 8200 | Discord bot integration — chat, image generation, search via Guaardvark backend |
| **GPU Embedding** | 8204 | GPU-accelerated text embeddings for faster indexing (CPU fallback) |
| **Video Editor** | 8207 | MLT/Shotcut + auto-editor timelines and renders for the Video Editor and music videos (CPU) |
| **zvec grep** | 7999 | Hybrid code search over a checkout for the agents, by meaning, keyword or ripgrep, as two MCP tools (trial) |

`plugins/training` is not a plugin: it holds command-line scripts for the text fine-tuning pipeline (transcript parsing, quality filtering, fine-tuning, export).

### Plugins Page (GPU Management)
- **Plugin cards** — each plugin shows name, description, version, status (running/stopped/starting/error), and health indicator
- **Start/Stop controls** — toggle individual GPU services on and off
- **Enable/Disable** — persistently enable or disable plugins across restarts (writes to `plugin_state.json`)
- **Per-plugin log viewer** — expandable log panel shows recent output from each service
- **Plugin configuration** — edit plugin settings (URL, timeout, model, batch size) through inline config panels

### VRAM Budget Bar
- **Live nvidia-smi monitoring** — polls GPU stats every 5 seconds via nvidia-smi subprocess
- **Visual VRAM bar** — shows used/total VRAM with color-coded thresholds (green/yellow/red)
- **GPU details** — displays GPU name, utilization %, temperature, and per-plugin estimated VRAM segments
- **Per-plugin overlay** — stacked segments show how much VRAM each running plugin is estimated to consume

### GPU Conflict Detection
- **Exclusive access enforcement** — Ollama and ComfyUI require exclusive GPU access; starting one automatically offers to stop the other
- **Pre-flight GPU checks** — video and image generation APIs verify GPU availability before queuing jobs, returning 409 Conflict if the GPU is in use by another service
- **Auto-switching** — the Video Generator page can automatically stop Ollama and start ComfyUI when needed

### Model Download Management
- **VideoModelsModal** — download any model in the video model registry from Hugging Face: the Wan2.2, CogVideoX, LTX, HunyuanVideo, PAN 2 and MiniMax H3 video models with their text encoders and VAEs, the ComfyUI image models, Real-ESRGAN and face restoration
- **ImageModelsModal** — download and manage Stable Diffusion model checkpoints
- **VoiceModelsModal** — download and manage Piper TTS voice models
- All modals show real-time download progress with speed (MB/s), downloaded/total size, and percentage
- Accessible from Settings page and relevant generation pages

### Plugins and extensions
A plugin is a sidecar process: a port, a health check, start and stop, a VRAM budget. Code that runs inside the backend (API blueprints, models, Celery tasks, tools, frontend routes) ships as an extension under `extensions/<id>/`; see [docs/EXTENSIONS.md](docs/EXTENSIONS.md).

---

## System Architecture

### Backend Stack
- **Flask 3.1** — HTTP server with about 100 REST API modules (auto-discovered)
- **SQLAlchemy + PostgreSQL** — ORM with about 67 models; Alembic migrations + a custom `schema_sync.py` (single master)
- **Celery + Redis** — async task processing with two worker pools (main + training/GPU), plus a research worker that an autoresearch run starts for itself and stops when it is done
- **LlamaIndex** — RAG pipeline with vector storage, entity extraction, hybrid retrieval
- **Ollama** — local LLM and embedding model inference (managed plugin)
- **ComfyUI** — video/image generation server supporting Wan2.2, CogVideoX, LTX-2.3, LTX-2.5, HunyuanVideo, PAN 2, MiniMax H3, Qwen-Image 2.1, MOSS-Image, FLUX 3 Klein, RIFE, Real-ESRGAN (managed plugin)
- **Socket.IO** — real-time bidirectional communication for streaming and progress

### Frontend Stack
- **React 19** with Vite build system
- **Material UI v9** — component library with custom dark themes
- **Zustand** — lightweight state management
- **Monaco Editor** — code editing
- **Socket.IO client** — real-time updates

### System Mapper
- **What it reads** — every Python and JavaScript file git tracks in the checkout (about 2,600 in this repository), each parsed once per change; nothing is imported or run
- **Constellation view** — d3-force layout of every module on the System Map page; imports made inside functions are drawn fainter than load-time imports
- **Import graph** — load-time imports, imports inside functions and `TYPE_CHECKING` imports kept apart; relative imports, each plugin folder as its own import root, `importlib.import_module` calls, modules started by a script, and the frontend's `@/` alias are resolved; cycles and hub modules come from load-time imports only
- **Inventories** — Flask routes and the frontend calls that reach them (a service's own base URL resolved), the endpoints each page reaches, Celery tasks, and every registered tool with its class, file and line, how the chat reaches it and whether MCP clients are offered it
- **Symbols and calls** — definitions with line ranges, and call sites resolved through each file's imports, best effort: a call on an object of unknown type matches by name only, and the answer says so
- **Subsystems** — 41 named areas defined in `backend/services/system_mapper/subsystems.json`; source files no subsystem claims are reported
- **Lifecycle tags** — `active`, `auto-loaded`, `dormant` (nothing outside tests imports it, and no task, route, tool, plugin or script reaches it), `test`, `script`, `config`, `archived`
- **Findings** — backend routes with no frontend caller and frontend calls with no route, URL collisions, import cycles, dormant and untested modules, unreachable or unregistered tools, backup files, functions referenced nowhere, and runtime-liveness drift; finding ids stay the same across rebuilds
- **Questions** — `system_map_query` (chat, MCP, `/sysmap <question>`, `GET /api/system-map/query`) answers where a feature lives, what calls a function, what depends on a module and which tests to run after changing it
- **Freshness** — the stored map is tied to the git HEAD, the file list and the newest file time; a read never rebuilds, and a changed tree is rebuilt in the background (about 7 s for this repository in a fresh process, about 1 s once its files have been read)

### Key Design Patterns
- **Modular API layer** — each feature gets its own Flask blueprint, auto-discovered via `blueprint_discovery.py`
- **Service layer** — business logic separated from HTTP handlers
- **Unified progress system** — all background operations report progress through a single Socket.IO channel
- **Environment isolation** — multiple instances can run on the same machine without interference
- **Graceful startup** — `start.sh` detects what needs setup and only does what's necessary

---

## Startup & Operations

### First Run
```bash
git clone https://github.com/guaardvark/guaardvark.git
cd guaardvark
./start.sh
```

First run:
1. Creates Python virtual environment and installs dependencies
2. Installs Node.js dependencies
3. Provisions PostgreSQL (requires system password once, then never again)
4. Starts Redis
5. Builds Whisper.cpp from source
6. Runs database migrations
7. Builds frontend
8. Starts Flask, Celery workers, and the frontend server (the production build; `--dev-server` serves from source)
9. Runs health checks
10. Agent virtual display (`:99`) starts **on demand** when you open Agent Screen or when agent tools need it — not at boot (5-minute idle shutdown after the viewer closes)

### Subsequent Runs
```bash
./start.sh          # Detects everything is set up, starts services instantly
./start.sh --fast   # Skip all checks, fastest possible startup
./stop.sh           # Stop all services
```

### Agent Display
```bash
./scripts/start_agent_display.sh start    # Bring up Xvfb + XFCE on :99
./scripts/start_agent_display.sh stop     # Tear it down
./scripts/start_agent_display.sh status   # Health check
```
Requires `sudo apt install xfce4 dbus-x11` on first setup.

### Dependency Reconciler
- **Branch-aware sync** — on `git checkout`, the reconciler inspects venv / requirements.txt / alembic head / package.json and re-syncs only what changed
- **Single-master-migration policy** — `schema_sync.py` is the authoritative migrator; `alembic upgrade head` is deprecated for application use
- **TDD-driven** — 87 tests cover the reconciler's behavior across branch switches, partial states, and rollback scenarios
- Drops the "I just switched branches and now nothing works" failure mode

### Environment Isolation
- Process tracking via PID files — only kills processes from this installation
- `GUAARDVARK_ROOT` anchors all path resolution
- Multiple instances can coexist on the same machine with different ports

### Logging
All logs in `logs/`:
- `backend.log` — Flask application
- `celery_main.log` — Main Celery worker (indexing, generation, health)
- `celery_training.log` — Training/GPU worker
- `celery_research.log` — Research worker (autoresearch runs; present only once a run has been started)
- `frontend.log` — Frontend build and server
- `setup.log` — Dependency installation
- `xfce_agent.log` — Agent's XFCE session output
- `x11vnc_agent.log` — VNC server for the agent display
- `test_results/` — Test execution output

---

*Built with local-first AI in mind. Your data, your hardware, your rules.*
