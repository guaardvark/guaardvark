# Guaardvark agent skills

Skill files that let an AI coding agent (Claude Code, Codex, Cursor, Grok Build, Antigravity, opencode, Gemini CLI, Zed, OpenClaw, or any MCP client) drive a running Guaardvark on the user's own machine.

Format: [Agent Skills](https://agentskills.io), one folder per skill with a `SKILL.md` (YAML front matter `name` + `description`, then instructions). Claude Code reads the same files from `~/.claude/skills/` or `.claude/skills/`.

## Install

Claude Code, from anywhere (the repository is a plugin marketplace):

```
/plugin marketplace add guaardvark/guaardvark
/plugin install guaardvark@guaardvark
```

It asks for the path of your Guaardvark checkout, starts the MCP server from there, and loads the skills as `/guaardvark:image` and so on.

Grok Build, from anywhere:

```bash
grok plugin marketplace add guaardvark/guaardvark
grok plugin install guaardvark --trust
```

The plugin comes from the plugin repository, pinned to a commit. Its server finds your checkout from `GUAARDVARK_ROOT` or from the pointer `guaardvark mcp install` saves.

Antigravity, from the Guaardvark checkout (opening the repository in Antigravity also loads it):

```bash
agy plugin install .agents/plugins/guaardvark
```

Every other client, from the Guaardvark checkout:

```bash
guaardvark mcp install
```

```bash
guaardvark mcp install --skills
```

The first writes the MCP server entry into every agent client it detects. The second also links these skills for Claude Code and gives Antigravity the plugin instead of a bare entry. `python -m backend.mcp install` is the same command without the CLI.

Cursor, Codex and OpenClaw read `.agents/skills/` in the project you open: open the Guaardvark checkout, or copy this folder into your own project.

Set `GUAARDVARK_URL` when the backend is not on `http://localhost:5000` (macOS default: 5055).

## Skills

Start with `setup`: it checks the backend, the plugins and the models, and lists the rest. The operating contract around all of them (preflight, announce before spending the GPU, human checkpoints, what not to do) is [`AGENT_GUIDE.md`](../../AGENT_GUIDE.md) at the repository root.

| Skill | Use it for |
|---|---|
| [setup](setup/SKILL.md) | connect, check what this machine can do, pick a toolset |
| [image](image/SKILL.md) | one image, instruction edits, cut-outs, outpaint, Cast characters, batches |
| [video](video/SKILL.md) | a clip from text or a picture, first and last frame, clips with sound, batches |
| [long-take](long-take/SKILL.md) | one unbroken camera move of 5 to 60 seconds; new footage that joins two clips |
| [explainer](explainer/SKILL.md) | a narrated motion-graphics explainer (VarkVid) from a brief, script or document |
| [music-video](music-video/SKILL.md) | a song in, a beat-cut music video out, with an approval gate |
| [film-crew](film-crew/SKILL.md) | a script or logline to a finished short, with casting and storyboard gates |
| [video-editor](video-editor/SKILL.md) | cut existing clips to a song, trim dead air, titles, GIFs, style analysis |
| [voice](voice/SKILL.md) | narration, text to speech, script markup, consent-gated voice cloning |
| [music](music/SKILL.md) | songs with lyrics, instrumentals, sound effects |
| [upscale](upscale/SKILL.md) | bigger and sharper images and video, up to 8K |
| [3d](3d/SKILL.md) | one picture or Cast sample to a textured 3D model (.glb) |
| [cast](cast/SKILL.md) | the same character, place or prop across renders; LoRA training |
| [models](models/SKILL.md) | add a Hugging Face model or LoRA from a link, list what is installed |
| [schedule](schedule/SKILL.md) | queue work for the night shift or a set time |
| [chat](chat/SKILL.md) | talk to Guaardvark's own chat, where the owner switched it on |
| [voice-team](voice-team/SKILL.md) | Mr. McBeak: a hands-free voice team of coding assistants, and jobs they do together |
| [workspace](workspace/SKILL.md) | projects, clients and websites: create, update, crawl a sitemap |
| [rules](rules/SKILL.md) | the standing rules chat follows, saved prompts, lessons |
| [knowledge](knowledge/SKILL.md) | answers from the user's indexed documents, Guaardvark's records, memory |
| [research](research/SKILL.md) | web search, reading a page, an SEO look at a page, long sources read whole |
| [content](content/SKILL.md) | written files, CSV tables, WordPress pages and bulk import files |
| [code](code/SKILL.md) | code search, repository map, dependency graph, the System Map |
| [swarm](swarm/SKILL.md) | parallel coding agents in git worktrees from a plan file |
| [outreach](outreach/SKILL.md) | supervised social drafts that never post without approval |
| [desktop](desktop/SKILL.md) | the media player; screen and app control where the owner allows it |
| [ops](ops/SKILL.md) | GPU, logs, plugins, sync to other machines, autoresearch, infographics |
| [backup](backup/SKILL.md) | make, pin, download and restore backups |
| [extensions](extensions/SKILL.md) | install a catalogued extension; which extensions and profile are loaded |
| [cli](cli/SKILL.md) | the `guaardvark` command, for checks and scripts or when MCP is not connected |
| [troubleshoot](troubleshoot/SKILL.md) | find why something is broken, stuck, slow or missing, and what fixes it |

Every skill states the MCP tool or REST route it uses; nothing here invents an endpoint.

Three things stay off for outside agents until the owner turns each on under Settings → Agents → Outside agents: chatting with Guaardvark's own chat, starting self-improvement fixes, and running screen tasks. The `chat`, `code` and `desktop` skills say what each one opens.

## Keeping them true

A skill is a promise that a tool or a route exists, so the promise is checked against the code:

```bash
python3 scripts/check_agent_skills.py
```

It reads the source without starting anything and fails when a skill names a route no blueprint declares or a tool nothing registers, when a front matter breaks the format, when a skill is missing from a routing table (this file, the `setup` skill, `AGENTS.md`, `AGENT_GUIDE.md`), or when a tool in one of the MCP server's toolsets is named by no skill. Run it after changing a route, a tool or a skill.

## Writing one

- One folder, one job, named for what the user asks for (`image`, not `comfyui`).
- The `description` says what the skill does and then when to use it, in the words a user would type. It is what an agent reads to decide whether to open the file; keep it under 1024 characters with no XML-like tags.
- Name the exact tool or route and the fields the handler reads. Copy limits from the tool's own description or the registry, not from memory.
- Say what the call returns and how to follow it (which id, which status call), what it costs in GPU time, and where it stops for the user.
- End with the rules that keep an agent honest: what must not be claimed, substituted or done without a yes.
- Add the skill to the table above, to the `setup` skill, and to the tables in `AGENTS.md` and `AGENT_GUIDE.md`, then run the check.
