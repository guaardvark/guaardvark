---
name: troubleshoot
description: >-
  Find out why a Guaardvark install is not working and say what fixes it: the backend not answering, a blank or stale web page, a plugin that will not start, a render that is stuck or fails, slow or silent chat, missing models, a GPU that is full, web search refused, an MCP tool that is missing or errors, an update that will not apply. Use when the user says something is broken, stuck, slow, missing or failing, asks for a health check, or wants a problem report to send.
---

# Troubleshooting Guaardvark

Work from the outside in: is it running, is it whole, what is it doing, what does it say. Read before you change anything; most of this skill is reads. Quote what the system reports, word for word, and give one likely cause and one fix.

`B=${GUAARDVARK_URL:-http://localhost:5000}` (macOS default port 5055). The `guaardvark` commands run from the checkout.

## 1. Is it running

| check | healthy | when it is not |
|---|---|---|
| `GET $B/api/health` | `status: "ok"`, `version`, `uptime_seconds` | no answer: the backend is down. The user starts it from the checkout (`./start.sh`, or `docker compose up`); you do not |
| the same answer's `restart_required` / `restart_reason` | false | true: files on disk are newer than what is running. Tell the user a restart is due and why |
| the same answer's `disk_version` against `version` | equal | different: an update was installed and the old code is still running |
| `GET $B/api/health/db` | `status` ok, `db_revision` equal to `head` | the database is behind the code: the user restarts with `./start.sh`, which checks migrations before it starts |
| `GET $B/api/health/frontend` | a current build | the web page is blank or old: the answer says what the build folder holds and when the last build was tried |
| `GET $B/api/meta/llm-ready` | `ready: true` with the `model` | chat has no model loaded: check the `ollama` plugin in section 2, and the chat models in the `models` skill |

`guaardvark status` prints all of this at a glance (server, chat model, workers, GPU, MCP), and `guaardvark health` is the one-line version.

## 2. Is it whole

- `guaardvark doctor --json` runs the environment health check. `guaardvark doctor --cli` checks only the CLI's own config, ports and mode. `guaardvark doctor --repair` changes the install: run it only when the user says to, after showing what the check found.
- `GET $B/api/plugins/status` lists every plugin and its state. A feature that answers 503 has its plugin off: `comfyui` for images and video, `audio_foundry` for voice and music, `upscaling`, `lora_trainer`, `swarm`, `video_editor`. `GET $B/api/plugins/<id>/health` and `GET $B/api/plugins/<id>/logs?lines=200` say why one will not start.
- Models: `GET $B/api/batch-video/models` and `GET $B/api/batch-image/models` carry `missing_files` for a model that is half there; `GET $B/api/audio-foundry/models` does the same for audio. "Not ready" names the model to install (the `models` skill).

## 3. What is it doing

- `inspect_gpu` (MCP), or `GET $B/api/gpu/memory/status`: what holds the card, how much is free, who has the exclusive lock. A render that "will not start" is usually waiting for another job; a failure with "out of memory" is two heavy models at once or a size too big for the card.
- `GET $B/api/jobs/active` lists what is running now; `GET $B/api/jobs?limit=20` lists recent jobs with their status. `get_generation_status(batch_id="<id>")` (MCP) reads one job by the id a tool returned, with its stage and its error.
- A job that has not moved: read its plugin's log before calling it stuck. Long steps (a model loading, a first render after a model switch) look idle from outside.

## 4. What does it say

- `read_logs` (MCP) tails a file under `logs/`. `guaardvark logs stats` counts errors and warnings across every service log, `guaardvark logs search "<text>"` finds a message, `guaardvark logs tail <service>` follows one.
- Read the lines around the time of the failure, not the last lines of the file. Quote the first error, since later ones are often its echo.

## Common symptoms

| the user says | look at | usual cause |
|---|---|---|
| "nothing loads" | `/api/health`, `/api/health/frontend` | backend down, or the web build missing or stale |
| "chat does not answer" or is slow | `/api/meta/llm-ready`, `/api/plugins/status` (`ollama`), `inspect_gpu` | Ollama stopped, no chat model installed, or a render holds the GPU and chat is waiting or on the CPU |
| "my render is stuck" | `get_generation_status`, `inspect_gpu`, the `comfyui` log | waiting for the GPU, ComfyUI stopped, or a model file missing |
| "it says plugin offline" or 503 | `/api/plugins/status` | the plugin is not running: `POST $B/api/plugins/<id>/start`, on the user's word |
| a render is refused with `COMFYUI_NOT_INSTALLED` (409, or 400 from `/api/batch-video`) | `GET $B/api/plugins/comfyui/update/check` (`installable`) | ComfyUI itself is not on this machine, though a model's files may be; nothing was queued. `POST $B/api/plugins/comfyui/install` on the user's word (it downloads from GitHub and PyPI), poll `GET $B/api/plugins/comfyui/update/status` until `succeeded`, then send the request again |
| "out of memory" | `inspect_gpu`, `/api/gpu/memory/status` | another model resident, or the size is beyond this card: offer a smaller size or model, never switch silently |
| "web search does not work" | `GET $B/api/settings/network_access` | Network Access is not Internet, or Web search is off. That is the user's switch |
| "my agent cannot see a tool" | `guaardvark mcp list-tools`, `guaardvark mcp doctor`, `GET $B/api/settings/outside_agents` | a toolset that leaves it out, the owner's policy in `data/config/mcp.json`, or an Outside agents switch that is off |
| "the MCP server does not connect" | `guaardvark mcp doctor` | a stale client config, or the backend not running; the doctor does a real handshake and names which |
| "it will not update" | `GET $B/api/update/status` | `refusal` says why (local changes, an unsigned tag, no network); `guaardvark update` is the user's to run |
| "nothing ran overnight" | `scheduled_jobs` (the `schedule` skill) | the window was closed, someone was at the machine, or the shift is paused |

## A problem report

`guaardvark report -o <folder>` writes a zip for a GitHub issue: the version, the platform and the tail of each log, with keys, tokens and the home folder removed. It works with the backend down too. Nothing is sent anywhere; the user decides whether to attach it. Tell them what is in it before they share it, since a log tail can still hold file names and prompts.

## Rules

- Report in a fixed shape: what was checked, the exact text that came back, the one likely cause, the fix and who has to do it, and what you can do meanwhile.
- Restarting the backend, a plugin or Ollama kills running jobs. Check `/api/jobs/active` first, say what would be lost, and wait for a yes. The backend itself is the user's to restart.
- Do not delete, reinstall, re-download or `--repair` to see if it helps. Find the cause first.
- "It works now" is a claim: make the same call that failed and quote its answer.
- When the checks all pass and the problem remains, say so plainly and offer the problem report. Do not invent a cause.
