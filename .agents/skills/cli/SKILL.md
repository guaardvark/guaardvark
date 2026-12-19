---
name: cli
description: >-
  Drive Guaardvark from a terminal with the `guaardvark` command when there is no MCP connection or a shell is the simplest way in: ask a question, search documents, make images, video, long takes, explainers, GIFs and audio, manage jobs, models, plugins, backups and rules, and check health. Use when the user wants a command to run or script, when the guaardvark MCP tools are not available, or when a one-line check is quicker than a route.
---

# The `guaardvark` command

The CLI talks to the same backend as the Studio and the MCP server. Install it from the checkout (`guaardvark setup` points it at a server and saves that). Every command takes `--help`, and most take `--json` for output a script can read: prefer `--json` and read fields, not the printed tables.

When the MCP tools are present, use them for generation: they return ids the status tool follows. Reach for the CLI for checks, for scripting, and when MCP is not connected.

## Is it up

| command | what it tells you |
|---|---|
| `guaardvark health` | one line: status, version, uptime |
| `guaardvark status` | server, chat model, workers, GPU and MCP at a glance |
| `guaardvark doctor` | the environment health check (`--repair` changes the install: only on the user's word) |
| `guaardvark mcp doctor` | the MCP server and each client's config, with a real handshake |
| `guaardvark logs stats` / `search` / `tail` | errors across the service logs, a message, one log followed |
| `guaardvark gpu` | GPU status and who holds it |

## Ask and find

- `guaardvark ask "..."` asks one question and prints the answer (`guaardvark "a question"` is the same). `guaardvark chat` holds a conversation and takes piped input.
- `guaardvark search "..."` returns the best-matching passages from the user's indexed documents, with their sources.

## Make

| command | makes |
|---|---|
| `guaardvark images` | images (`generate`, with `--lora <id>[:strength]`) |
| `guaardvark videos` | video clips (`generate`, with `--lora` and `--text-encoder`) |
| `guaardvark long-take` | one unbroken camera move of up to a minute |
| `guaardvark bridge` | new footage that joins two videos |
| `guaardvark varkvid` | a narrated explainer from a brief |
| `guaardvark gif <document id or file name>` | a GIF from a video in the library (`--start`, `--length`, `--fps`, `--width`, `--aspect`, `--once`). A file that is only on disk goes in first with `guaardvark files upload` |
| `guaardvark audio` | speech (`tts`), music and sound effects |
| `guaardvark style` | a video's measured style, and style recipes |
| `guaardvark music-video`, `guaardvark film-crew` | plans and productions; approving and rendering stay in the Studio |
| `guaardvark generate` | written content |

Each of these follows the same limits and gates as its skill: read the skill for what the fields mean and where a job stops for the user. The command's own `--help` is the authority on its flags; do not guess one.

## Keep and run

`guaardvark jobs` and `guaardvark tasks` (background work), `guaardvark models` (chat models), `guaardvark plugins` (start and stop services), `guaardvark extensions` (install add-ons), `guaardvark backup` (the `backup` skill), `guaardvark rules` (the `rules` skill), `guaardvark projects`, `clients`, `websites` and `files` (the `workspace` skill), `guaardvark index` and `rag` (indexing), `guaardvark swarm` (the `swarm` skill), `guaardvark outreach`, `guaardvark settings`, `guaardvark update` and `guaardvark report` (a problem-report zip; nothing is sent).

## Rules

- `guaardvark start` and `guaardvark stop` start and stop the whole app and kill running jobs. They are the user's to run.
- `guaardvark update`, `guaardvark backup restore`, `guaardvark doctor --repair` and any `delete` change the install or its data: state what will happen and run them on a clear yes.
- A command that prints a job or batch id has queued work, not finished it. Follow the id (`guaardvark jobs`, or `get_generation_status` over MCP) before saying it is done.
- Quote the command you ran and what it printed. When a command is refused, the refusal is the answer; do not look for another way around it.
