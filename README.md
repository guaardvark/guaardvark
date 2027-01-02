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

**The self-hosted AI studio.** Make video, pictures, songs and voices, chat with your own files, and put agents to work on a real desktop, all on the graphics card you already own. The [Android app](#android-app) runs it from your phone.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![CI](https://github.com/guaardvark/guaardvark/actions/workflows/ci.yml/badge.svg)](https://github.com/guaardvark/guaardvark/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/guaardvark?label=PyPI&color=blue)](https://pypi.org/project/guaardvark/)
[![Android app on Google Play](https://img.shields.io/badge/Google%20Play-Android%20app-34A853?logo=googleplay&logoColor=white)](https://play.google.com/store/apps/details?id=com.guaardvark.mobile)
[![Discord](https://img.shields.io/badge/Discord-join%20us-5865F2?logo=discord&logoColor=white)](https://discord.gg/bBjYXJxRNX)
[![GitHub stars](https://img.shields.io/github/stars/guaardvark/guaardvark?style=social)](https://github.com/guaardvark/guaardvark/stargazers)

[Install](#quick-start) · [What fits your card](#will-it-run-on-my-machine) · [What it does](#features) · [Android](#android-app) · [Help build it](#get-involved) · [Full guide](docs/guide.md) · [中文](README_zh.md)

https://github.com/user-attachments/assets/b54e1dbd-85af-4a1e-9a92-26752de7ac43

</div>

On your phone right now? Join the [Discord](https://discord.gg/bBjYXJxRNX) and type a picture idea in **#imagine**. Guaardvark draws it.

## Quick start

On Linux with an NVIDIA card, paste this in a terminal:

```bash
curl -fsSL https://guaardvark.com/install.sh | bash
```

When it finishes, open **http://localhost:5173**. The installer fetches a chat model that suits your machine, so you can start typing straight away. For pictures and video, pick a model and press Install; it downloads once and stays on your disk.

A brand-new Ubuntu needs `sudo apt install -y curl git` before that line. If you'd like to read the script first, it's [install.sh](install.sh) in this repository.

On something else? There are steps for [Windows 11](INSTALL.md#install-windows-11-through-wsl2), [Docker](INSTALL.md#alternative-docker-linux), [Macs with Apple Silicon](INSTALL.md#install-macos-apple-silicon) and [AMD Radeon](docs/HARDWARE.md#amd-rocm).

## Will it run on my machine?

| Your machine | What you get |
|---|---|
| **16 GB NVIDIA** | The whole studio on one card: pictures, video, songs, voices, LoRA training, Film Crew, chat and agents |
| **8 to 12 GB NVIDIA** | Chat with your files, screen agents, SDXL pictures, upscaling and Wan 2.2 video, plus songs at 12 GB |
| **24 GB and up** | Everything above with room to spare, and the largest MiniMax H3 builds (24 and 48 GB) |
| **AMD Radeon on Linux** | The `latest-rocm` Docker image. An RX 7900 XTX has run a 27B chat model, document search and SDXL Turbo with it, and Wan 2.2 14B video through ComfyUI in a second container |
| **No graphics card** | Chat with your files, voice in and out, coding swarms, the video editor and the MCP server |

[docs/HARDWARE.md](docs/HARDWARE.md) has the numbers model by model.

## <a id="why-guaardvark"></a>Features

### <a id="local-video-image-music-and-voice-generation"></a><a id="video-generation"></a><a id="images-and-upscaling"></a><a id="music-sound-and-voice"></a><a id="directors-film-crew-music-videos-and-the-editor"></a><a id="lora-training-and-consistent-characters"></a>Video, pictures, songs and voices

<p align="center"><img src="docs/media/readme/video.gif" width="100%" alt="A prompt typed into Video Gen, then finished dance clips opened one after another with their model, seed and settings"></p>

There are 15 video models in here, Wan 2.2, LTX-2.5 and HunyuanVideo among them, and MiniMax H3 records dialogue and sound along with the picture. Open a clip you made and it shows you the prompt, model and seed.

Drop in a song and the music video director finds the beat, draws a storyboard for you to approve, then cuts the clips to it. Hand Film Crew a one-line idea and it writes the script, picks the cast, draws the storyboard and edits the short. For something longer, a long take is directed clip by clip with your notes between the pictures.

Five photos are enough to train a character LoRA on your own card, and that character can then turn up in your pictures, your music video and your film. [More on generation](docs/guide.md#local-video-image-music-and-voice-generation)

### <a id="chat-with-your-own-files-local-rag"></a>Chat with your own files

<p align="center"><img src="docs/media/readme/chat.gif" width="100%" alt="A question about a film's score agreement answered in Guaardvark chat, naming the document it came from"></p>

Drop in PDFs, Word files, spreadsheets or code and ask about them. Answers name the document they came from, and `guaardvark search` shows you the matching passages with their scores. [How retrieval works](docs/guide.md#chat-with-your-own-files-local-rag)

### <a id="agents-that-use-a-real-desktop-and-browser"></a><a id="parallel-coding-agents-swarm"></a>Agents with a desktop of their own

An agent gets its own Ubuntu desktop, separate from yours. It looks at the screen, moves the mouse, types and browses, and you can watch from any page or stop it. For code, a swarm puts up to 20 agents on one repository, each in its own git worktree, and merges the work back in order. [Desktop agents](docs/guide.md#agents-that-use-a-real-desktop-and-browser) · [Swarm](docs/guide.md#parallel-coding-agents-swarm)

### <a id="more-built-in"></a><a id="self-improvement-system-map-and-code-intelligence"></a>Also in the box

Upscaling to 8K, [voice chat and consent-gated voice cloning](docs/guide.md#music-sound-and-voice), [a video editor](docs/guide.md#directors-film-crew-music-videos-and-the-editor), [memory that carries between chats](docs/guide.md#more-built-in), [a map of its own source code](docs/guide.md#self-improvement-system-map-and-code-intelligence), a [Discord bot](plugins/discord/), WordPress publishing, scheduled jobs and backups. Everything is listed in [CAPABILITIES.md](CAPABILITIES.md), and there are [short videos of most of it working](https://www.youtube.com/playlist?list=PLYycooXIy1Qs).

## Android app

<p align="center"><img src="docs/media/readme/android.gif" width="100%" alt="Guaardvark on an Android phone: a picture prompt typed on the phone, then the finished picture, video and song playing in the app, and its model picker, agents, media viewer and System Map"></p>

[Guaardvark Mobile](https://play.google.com/store/apps/details?id=com.guaardvark.mobile) is free on Google Play. Type a prompt on the couch, your computer renders it, and the picture, video or song comes back to the phone with a notification when it's done. You can chat, talk hands-free, watch an agent's screen and approve what's waiting for you.

Away from home it connects over your own Tailscale network: turn on Remote Access in Settings and scan the QR code. [What the app does](docs/guide.md#android-app) · [Source](mobile/android/README.md)

No Google Play on your phone? The same app is an APK on the [3.12.3 release](https://github.com/guaardvark/guaardvark/releases/tag/v3.12.3). The two are signed with different keys, so neither updates over the other: to switch, uninstall the one you have first, then pair the phone again.

## Connect your coding agent

Claude Code, Codex, Cursor, Grok, Gemini CLI and others can use your Guaardvark over MCP, so you can ask for "a music video from this song" in the same window you write code in. Open a new terminal in your Guaardvark folder:

```bash
guaardvark mcp install
```

It finds the agents on your machine and sets each one up. There are more than 50 tools and 31 [skills](.agents/skills/README.md) behind it, and [plugins for Claude Code, Grok Build and Antigravity](docs/guide.md#connect-your-coding-agent).

## Privacy and safety

Your files, chats and models stay on your computer. Guaardvark has no account to make and no cloud key to buy, and with your models downloaded it works with the network unplugged.

Web search, posting and every other way out are listed in one file, [`egress.json`](scripts/inbound_guard/egress.json), and each waits until you turn it on or start it. Posts wait for your yes, and a voice is cloned only after you confirm you have the right to use it. [The details](docs/guide.md#privacy-and-safety) · [Report a vulnerability](SECURITY.md)

## Get involved

Some of these take five minutes and none of the starter tasks needs a graphics card.

- **Say how it ran.** [The hardware form](https://github.com/guaardvark/guaardvark/issues/new?template=hardware_report.yml) takes any card. 8 and 12 GB cards, Radeons and Macs help the most, and confirmed results go in the hardware guide with your name.
- **Pick a starter task.** [Each one](https://github.com/guaardvark/guaardvark/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22) names the files, the steps and what counts as done. Comment on it and it's yours.
- **Fix a translation.** The interface comes in other languages, and a sentence that sounds wrong to you is [worth correcting](docs/LOCALIZATION.md#correcting-a-translation).
- **Something broke?** Settings → About → Report a problem writes a zip you can attach to [a bug report](https://github.com/guaardvark/guaardvark/issues/new?template=bug_report.yml).

New here? [Start here](https://github.com/guaardvark/guaardvark/issues/670) sorts all of this by how much time you have, and [CONTRIBUTING.md](CONTRIBUTING.md) walks through a first pull request. Questions go to [Discord](https://discord.gg/bBjYXJxRNX), [Discussions](https://github.com/guaardvark/guaardvark/discussions) or [r/Guaardvark](https://www.reddit.com/r/Guaardvark/).

## Find the rest

| Looking for | It's in |
|---|---|
| <a id="running-guaardvark"></a><a id="install-by-hand"></a><a id="requirements"></a><a id="pick-a-profile"></a><a id="find-your-way-around"></a><a id="making-it-fast"></a>Every install route, start and stop options, versions needed | [INSTALL.md](INSTALL.md) and [the guide](docs/guide.md#running-guaardvark) |
| <a id="cli"></a>The `guaardvark` command (`pip install guaardvark`) | [CLI](docs/guide.md#cli) |
| <a id="mcp-server-agent-skills-and-agent-plugins"></a>MCP server settings and plugins | [docs/mcp.md](docs/mcp.md) |
| <a id="how-guaardvark-compares"></a>How it compares with ComfyUI, Open WebUI, cloud services and agent-driven studios | [Comparison](docs/guide.md#how-guaardvark-compares) |
| <a id="architecture"></a>How it's built | [Architecture](docs/ARCHITECTURE.md) |
| <a id="faq"></a><a id="roadmap"></a>Common questions and what's coming | [FAQ](docs/guide.md#faq) and [roadmap](docs/guide.md#roadmap) |
| <a id="watch-it-work"></a>All the episodes, with what each one shows | [Watch it work](docs/guide.md#watch-it-work) |
| What changed | [CHANGELOG.md](CHANGELOG.md) |

## Support the Project

A star helps other people find Guaardvark. You can also chip in through [GitHub Sponsors](https://github.com/sponsors/guaardvark), [Ko-fi](https://ko-fi.com/albenze) or [PayPal](https://paypal.me/albenze).

Help and feedback: **support@guaardvark.com**. Press, partnerships and business: **info@guaardvark.com**.

## License

[MIT](LICENSE), copyright (c) 2025-2026 Dean Albenze. "Guaardvark"™ and the logo are trademarks of Dean Albenze; [TRADEMARK.md](TRADEMARK.md) says what you can do with the name without asking.

<!-- mcp-name: io.github.guaardvark/guaardvark -->
