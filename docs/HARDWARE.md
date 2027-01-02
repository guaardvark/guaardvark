# Hardware Guide

Which Guaardvark features actually run on your machine, tier by tier.

Every number below comes from the code: the VRAM budgets the GPU orchestrator
debits per job, the preflight gates that refuse work, and the download sizes in
the model registry. Treat them as design targets and calibrated estimates — not
formal benchmarks (a measured benchmark suite is a planned follow-up). Where
something is untested we say so and under-promise.

## The short answer

| Tier | GPU VRAM | What to expect |
|------|----------|----------------|
| **A — CPU-only / no NVIDIA GPU** | none | Chat + RAG (keyword-first retrieval), voice in and out, the parallel coding-agent Swarm, the video editor, MCP. Pictures with the smaller image models, about five minutes each. No video or music generation; no upscaling. |
| **B — Entry GPU** | 8–12 GB | Everything above, plus vector RAG, screen agents, SD/SDXL-class image generation, upscaling, and (at 12 GB) music generation. Video: the Wan 2.2 TI2V-5B renders from 6 GB (held whole on 12 GB) and the Wan 2.2 14B image-to-video from 8 GB; every other video model needs 16 GB. |
| **C — Design target** | 16 GB | The whole studio: every image model, every video model except the two larger MiniMax H3 builds (24 GB and 48 GB), music, sound effects and voices, LoRA training, Film Crew, music videos. |
| **D — Headroom** | 20–24 GB+ | Concurrency and quality upgrades: two resident LLMs, heavier image models preferred automatically, text encoders stay on-GPU, larger agent step budgets, full-batch LoRA training. |

A single NVIDIA (CUDA) GPU is the primary target. AMD and Apple Silicon support
is partial — see the sections at the end.

The canonical question — **"can I run this on a 12 GB card?"** — has a clean
answer: yes for chat, RAG, screen agents, SD/SDXL images, upscaling, music, and
voice; for video, the Wan 2.2 TI2V-5B (held whole on a 12 GB card) and the
Wan 2.2 14B image-to-video. The video preflight checks total VRAM against each
model's floor, with ~0.5 GB of grace; the Wan 14B text-to-video, LTX, Hunyuan,
CogVideoX, MiniMax and PAN 2 models need 16 GB (so "16 GB" cards that report
15.9 GB pass).

On first run, `./start.sh` detects your hardware (written to
`~/.guaardvark/hardware.json`) and derives the PyTorch build, Ollama server
tuning, and default models from it — see
`backend/services/hardware_policy.py`. You don't pick a tier; the system adapts.

## Tier A — CPU-only

What works, and how the system adapts:

- **Chat + RAG.** Ollama runs the default models on CPU. Without a GPU that
  has room for `gemma4:12b`, a machine gets `qwen3.5:4b` (3.3 GB download,
  reads images too), or `qwen3.5:2b` with 5 GB of RAM or less (a 4 GB
  Raspberry Pi), plus `nomic-embed-text`. With no GPU, models are kept resident
  in RAM instead of being unloaded, so you pay the load cost once.
- **Retrieval degrades honestly.** Advanced (vector) RAG defaults off on
  CPU-only hosts; retrieval falls back to keyword-only search under memory
  pressure rather than thrashing.
- **Voice.** Speech-to-text (whisper.cpp) is a CPU build. Kokoro TTS is
  near-realtime on CPU; Chatterbox TTS works on CPU but is slow.
- **Coding agents.** The Swarm Orchestrator (parallel coding agents in git
  worktrees) declares zero VRAM and no GPU requirement.
- **Pictures, slowly.** Stable Diffusion 1.5 models (Realistic Vision, Epic
  Realism) render on the processor: about five minutes for one picture on four
  cores, with 11 GB of RAM for Guaardvark. Z-Image and Krea 2 refuse to run there.
- **Not available:** video and music generation, and upscaling — all
  require an accelerator. The video pipeline refuses outright with
  "GPU required for video generation" when no NVIDIA GPU is detected.
- **Screen agents: not validated on CPU.** There is no hard GPU gate on the
  agent path, but every See-Think-Act iteration is a vision-model inference;
  on CPU expect it to be far too slow to be useful. Treat agents as GPU
  territory.

## Tier B — entry GPU (8–12 GB)

- **Chat, RAG, and vision** are comfortable; the chat pipeline budgets ~8 GB
  for the resident LLM.
- **Screen agents work**, with a reduced step budget: below 16 GB VRAM an agent
  task gets 10 steps instead of 20.
- **Image generation** is realistic with SD (~4 GB working estimate) and
  SDXL-class models: ~8 GB loaded whole on 10 GB cards and up, ~5.7 GB below
  that, where SDXL runs with model offload (measured on an 8 GB GTX 1080).
  Z-Image is booked at ~6.4 GB for a 1024×1024 picture on cards up to 18 GB,
  where its weights pass through the card in groups: it fits a 12 GB card, and
  on 8 GB it starts only when almost nothing else is using the card. It also
  needs ~21 GB of system RAM. FLUX.1 is booked at 12 GB, which a 12 GB card
  cannot give it beside the desktop.
- **Upscaling** runs fine (~1.5 GB, tiled to avoid OOM).
- **Music generation** (ACE-Step, ~10 GB, runs exclusively) fits on 12 GB —
  the orchestrator evicts everything else first — but not on 8 GB. FX
  generation (~6 GB) and TTS (≤ 2 GB) are fine on both.
- **Video generation runs two Wan 2.2 models** on these cards. The TI2V-5B
  renders on cards from 6 GB and is held whole on 12 GB cards; below that its
  weights stay in system memory and pass through the card as it samples. The
  14B image-to-video (and first-and-last-frame) renders from 8 GB, with the
  weights the card cannot hold kept in system memory. Both floors were
  measured on a 16 GB card with a second process holding all but 8 GB (and
  6 GB for the 5B) and 59 GB of system memory, not on a real 6 or 8 GB card.
  Less system memory has not been tried; under Windows/WSL, how much Ubuntu
  gets depends on the WSL memory cap (`memory=` in `.wslconfig`).
- **The Wan 2.2 14B text-to-video needs 16 GB**; whether it can page the way
  the image-to-video model does has not been measured. LTX-2.3/2.5, Hunyuan,
  CogVideoX-5B, MiniMax and PAN 2 also require a 16 GB-class card. The Low
  VRAM preset reduces frames/resolution/steps but does not bypass this gate —
  it exists to keep 16 GB cards inside budget.

## Tier C — the 16 GB design target

One 16 GB card runs the whole studio ("the 16 GB ceiling is the design target" —
`hardware_policy.py`):

- Every image model: Z-Image Turbo, FLUX.1, FLUX 3 Klein, Krea 2, Qwen-Image 2.1,
  MOSS-Image and SDXL, and the Qwen-Image-Edit, FLUX Kontext and MOSS-Image
  editors, each needing 6–14 GB, and MiniMax H3 Stills, which renders from the
  H3 video model's files and needs a 16 GB card (`video_model_registry.py`,
  `media_model_registry.py`).
- Every video model except the two larger MiniMax H3 builds (Int8 unpruned for
  24 GB, BF16 for 48 GB): Wan 2.2 14B and 5B, LTX-2.3 FP8, LTX-2.5 Int8,
  HunyuanVideo 13B, CogVideoX-5B, PAN 2 (Int8, and NVFP4 for RTX 50 cards), and
  MiniMax H3 Int8 and H3 Reference Int8 with their own soundtrack. LTX-2.3 FP8 and
  LTX-2.5 Int8 were made for 16 GB Ada-generation cards.
- Image pipelines switch on sequential CPU offload by themselves on cards
  ≤ 18 GB, and Wan's text encoders sit on the CPU on cards ≤ 20 GB. No settings
  to find.
- The GPU orchestrator gives each render the card it needs: Film Crew and
  music-video renders claim ~14 GB and move the chat model and ComfyUI caches
  out first, chat reloads afterwards, and the next render starts as soon as the
  card is free (see the contention section).

Everything Guaardvark does runs on that one card: Video Generation, Image Generation, Image Editing, Infographics, Upscaling (4K/8K), Music Generation, Sound Effects, Text to Speech, Voice Cloning, Voice Chat, RAG (Chat With Your Files), Local Chat, Plan Mode, Film Crew Agents, Music Video Director, Video Editor, LoRA Training, Cast Library (Consistent Characters), Agent Screen, Desktop Control, Coding Agents (Swarm), Code Editor, System Map, Self-Improvement, Autoresearch, MCP Server and Client, Agent Skills, Claude Code, Grok and Antigravity Plugins, CLI, GPU Orchestrator, Plugin Manager, Multi-Machine Sync, File Manager, Projects, Clients and Websites, Notes, Jobs and Scheduling, Backups, Social Posting, WordPress, Discord Bot, Inbound Code Guard, Works Offline, 12 Interface Languages.

## Tier D — headroom (20–24 GB+)

- **≥ 20 GB:** Ollama serves 2 parallel requests and keeps 2 models loaded
  (16 GB cards serve 1 and keep 2, smaller ones 1 and 1); the heavier Krea2
  model becomes the preferred automatic image model; Wan's text encoders stay
  on the GPU.
- **> 24 GB:** agent tasks get a 30-step budget (vs 20 at 16 GB); LoRA
  training runs at its top configuration (batch 4, 4096 sequence length, no
  CPU offload — the 24 GB-class ladder in
  `backend/services/hardware_service.py`).
- CogVideoX-5B is happiest here (20 GB recommended).

## One GPU, many models — contention is managed, not free

Running Ollama, ComfyUI, and audio backends against one card only works
because a set of arbitration layers coordinates them
(`backend/services/gpu_resource_policy.py` enumerates them):

- **GPU Memory Orchestrator** — every heavy job debits a VRAM budget before
  touching the card (images ~8–12 GB, video ~14 GB, music ~10 GB exclusive)
  and is refused or queued if it doesn't fit, with a ~10% safety margin.
- **Job gate + cross-process lock** — heavy renders are exclusive: they evict
  the resident chat model (it reloads afterwards) and free ComfyUI's caches.
- **RAM admission gate** — system RAM and swap are checked before big loads.

Practical consequences: a resident chat model and a video render cannot share
a 16 GB card, so the system doesn't try — evict-and-reload is the designed
behavior, not a bug. Your desktop compositor also permanently holds
~600–800 MB of VRAM, which the budgets account for.

## System RAM, swap, and disk

- **≤ 8 GB RAM, or ARM without an NVIDIA or Apple GPU:** the bootstrap
  installs `qwen3.5:4b` (`qwen3.5:2b` at 5 GB or less). An ARM machine with an
  NVIDIA GPU (GB10 / DGX Spark, Jetson) and more than 8 GB is judged by its GPU
  memory like any other: `gemma4:12b` when it has room (12 GB of GPU memory, or
  16 GB on a Mac), `qwen3.5:4b` when it does not.
- **Image generation uses serious system RAM** when CPU offload kicks in:
  calibrated figures range from ~10 GB (SDXL) to ~21–24 GB (Z-Image / Krea2)
  of resident memory per job. 32 GB of system RAM is a sensible floor for the
  generation stack; 64 GB is comfortable.
- **Big GPU, small RAM (cloud shapes):** the system-RAM gate applies no matter
  how large the card is. Z-Image and Krea2 always run with CPU offload, so
  their weights live in system RAM between stages even on a 24 GB GPU. A
  16 GB-RAM VM such as Google Cloud's `g2-standard-4` (one 24 GB L4) can
  never hold them: a job whose RAM need plus the floor (10% of total RAM, at
  most 6 GB) is more than all the RAM the system has is refused at once with
  `Not enough system RAM`, instead of waiting for RAM that cannot come free.
  The 32 GB `g2-standard-8` admits them. On such a machine Manage Image Models
  shows each model's RAM need, warns before installing one that cannot fit,
  and suggests the best one that does (SDXL on 16 GB); Auto renders with an
  installed model that fits. Swap does not count toward the gate.
- **Under WSL2 (Windows)** the RAM that counts is what Ubuntu sees (`free -h`
  in Ubuntu), not the PC's total: WSL gives Ubuntu half of the PC's RAM unless
  `memory=` is set under `[wsl2]` in `%UserProfile%\.wslconfig`. `./start.sh`
  prints that figure under its ready card, and the RAM refusal says how to
  raise it. Steps are in [INSTALL.md](../INSTALL.md#install-windows-11-through-wsl2).
- **While a picture renders**, it is stopped when free RAM falls below 15% of
  total RAM, at most 8 GB: 8 GB from about 54 GB of RAM up, 4.8 GB at 32 GB,
  2.25 GB at 15 GB. Like the admission floor it is a share of total RAM with a
  cap. `GUAARDVARK_MIN_FREE_RAM_GB` pins it.
- **Swap:** ≥ 16 GB swap with low swappiness is recommended so a spike
  degrades instead of freezing the desktop — setup commands are in
  [INSTALL.md](../INSTALL.md).
- **Disk:** generation models are multi-GB downloads (Wan 2.2 5B ~9.5 GB,
  FLUX ~12.6 GB, CogVideoX ~11 GB, LTX-2.5 ~20 GB plus companion files).
  Plan on tens of GB free for a full video stack, plus ~8 GB of headroom for
  the CUDA Python stack itself.

## Apple Silicon (macOS)

Partial, actively improving — tracked in
[#43](https://github.com/guaardvark/guaardvark/issues/43).

- **Works:** chat, RAG, and voice through Ollama (which uses Metal on its
  own); the install and startup path; the video editor (with `melt`/Shotcut
  installed).
- **Verified on Apple Silicon:** offline image generation for the Z-Image
  and Krea 2 families runs natively on Metal (MPS; #183, live renders), and
  LoRA training runs on MPS (#182; slow, with timeouts raised to match).
- **Default chat model by memory:** a Mac with 16 GB or more gets
  `gemma4:12b`; one with less gets `qwen3.5:4b`.
- **Not verified by this project:** video generation through ComfyUI on
  Metal (no render on a Mac is on file); the other offline image families
  on MPS; the offline (diffusers) video path, which has an MPS branch with
  tentative, advisory limits untested on real Apple hardware.
- **Not available:** the agent virtual desktop (X11-only: Xvfb + XFCE +
  x11vnc).

## AMD (ROCm)

Partial. Detection installs the ROCm PyTorch build and reads VRAM through `rocm-smi` (one shared probe for the load gate, the hardware profile, the GPU coordinator, the video preflight and the system metrics). The published image `docker.io/guaardvark/guaardvark:latest-rocm` (and `<version>-rocm` from 3.6.0 on) is PyTorch 2.14.1 on ROCm 7.2 and includes `rocm-smi`; a local build with `--build-arg TORCH_CHANNEL=rocm7.2` includes it too. A source install (`./start.sh`) on an AMD card installs the same PyTorch 2.14.1 from the ROCm 7.2 index; `GUAARDVARK_ROCM_WHL=rocm6.3` in the environment or `.env` picks an older ROCm channel instead.

**Checked on an RX 7900 XTX (24 GB) with a Radeon 780M iGPU**, Nobara 44 (Fedora
based, SELinux disabled), ROCm 7.1.1 on the host, rootless Podman with the
Quadlet units in `docker/quadlet/`:

- Chat with `qwen3.5:9b` and `qwen3.8:27b` (the 27B model at a 32768 context), including a picture attached in chat.
- RAG over text and PDF files, SDXL Turbo image generation.
- Wan 2.2 14B (GGUF Q5_K) video generation through a ComfyUI in another container
  (see the Quadlet README). The Wan 2.2 5B model ran on the same setup, but its
  clips were unusable there, so it is not listed as working.
- System metrics (temperature, utilisation, VRAM) through `rocm-smi`.

**A source install on the same machine** (Python 3.12, `./start.sh` with PostgreSQL, Ollama and ComfyUI already running outside it): PyTorch 2.14.1+rocm7.2 sees both GPUs and computes on the 7900 XTX, chat answers, and a FLUX 3 Klein picture renders through that ComfyUI.

Not covered by these runs: training, music and voice generation, Film Crew,
the agent screen on AMD, and any card other than the 7900 XTX.

**What a container needs.** `AddDevice=/dev/kfd` and `AddDevice=/dev/dri` (under Docker Compose, `docker-compose.rocm.yml` passes both; not yet run on AMD hardware). On the
checked host both devices are world-readable, and the backend found both GPUs
without `GroupAdd=keep-groups` and without `SecurityLabelDisable=true`. Hosts
where the device nodes belong to the `video`/`render` groups, or where SELinux is
enforcing, may need them (the units keep both lines); that was not tested.

With an integrated GPU next to a discrete AMD card, both are listed as GPUs. The
VRAM checks (load gate and hardware profile) use the card with the most VRAM. To
make PyTorch use only the discrete card, set `HIP_VISIBLE_DEVICES=0` in the
environment of the backend (for example `Environment=HIP_VISIBLE_DEVICES=0` in a
container unit). The numbering can differ between `rocm-smi` and PyTorch;
`torch.cuda.get_device_properties(0)` shows which card is device 0.

Checked on an RX 7900 XTX with a Radeon 780M iGPU: `torch.cuda.device_count()` is
2, and 1 with `HIP_VISIBLE_DEVICES=0`.

## Where these numbers live

For contributors updating this guide: hardware detection and policy are in
`backend/services/hardware_policy.py` and `hardware_detector.py`; per-model
VRAM budgets and the video preflight floors (`vram_mb` per model and
`min_vram_gb` per family, or per model where one declares its own) in
`backend/services/video_model_registry.py`; still-image prices in
`IMAGE_FAMILY_SPECS` in `backend/services/media_model_registry.py`, read by
`image_render_limits.family_still_vram_mb`; arbitration in
`backend/services/gpu_memory_orchestrator.py` and `gpu_resource_policy.py`;
plugin budgets in each `plugins/*/plugin.json` (`vram_estimate_mb`).

See also: [README Requirements](../README.md#requirements) ·
[CAPABILITIES.md](../CAPABILITIES.md) · [ARCHITECTURE.md](ARCHITECTURE.md)
