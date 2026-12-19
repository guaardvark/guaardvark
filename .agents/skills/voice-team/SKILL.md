---
name: voice-team
description: >-
  Set up and run Mr. McBeak, Guaardvark's hands-free voice team: a listener that hears the user, a team of coding assistants (Claude Code, Codex, Grok, Antigravity, Cursor, Guaardvark, a local Ollama model) each with a name and a voice, questions answered aloud, and jobs the team works on together. Use when the user wants to talk to their agents by voice, asks to install or start Mr. McBeak or the Voice Team, wants a member added or its voice changed, wants the microphone opened or closed, or wants the team given a job.
---

# The voice team (Mr. McBeak)

Mr. McBeak is an extension in its own repository. Installed, it adds a Mr. McBeak card on the Plugins page, a Voice Team page, and `/api/mcbeak` in the Guaardvark server. Everything is local: speech is recognised and spoken on this machine. The assistants on the team are the user's own, and one that is a cloud assistant sends what it is asked to its own service, as it does in a terminal.

`B=${GUAARDVARK_URL:-http://localhost:5000}`. `mcbeak` is its own command.

## Is it there, and is it listening

- `GET $B/api/extensions/mcbeak/status`: `state` is `installed`, or says what an install would do. Not installed: the `extensions` skill installs it (a download of about 2.6 GB, on the user's yes, then a Guaardvark restart by the user).
- `GET $B/api/mcbeak/status`: `running: false` means the listener is off. It is the `mcbeak` plugin, off until the user turns it on: `POST $B/api/plugins/mcbeak/enable` when `GET $B/api/plugins/status` shows it disabled, then `POST $B/api/plugins/mcbeak/start`; `/stop` stops it.
- **Starting it opens this machine's microphone.** Never start it unasked, and say that it will be listening before you do. "Set it up" covers installing; ask before the microphone opens. `POST $B/api/mcbeak/listening {"on": false}` closes the microphone and leaves the assistants and their work running; `{"on": true}` opens it again.
- `mcbeak --doctor` checks its configuration and what each member needs, without asking anyone anything. `mcbeak --mic-check` measures room noise and the user's voice; it needs the user at the microphone.

## The team

`GET $B/api/mcbeak/team` returns `members` (each with `name`, `kind`, `model`, `folder`, `permissions`, `voice`, and `missing_program` when its command is not installed), the `kinds` a member can be, which kinds are cloud (`cloud_kinds`), `groups`, and the `voices` to choose from.

- Each member is called by name: "Hey Codex, ...". "Hey team, ..." asks everyone, and each answers once.
- Change the team with `PUT $B/api/mcbeak/team {"members": [...], "groups": {...}}`: send the whole list back with the change made. `mcbeak team add NAME [KIND]` and `mcbeak team remove NAME` do one change from a terminal.
- A member's voice is its `voice` in that list. `GET $B/api/mcbeak/voice-sample?voice=<id>&name=<member>` returns a WAV of it. You cannot hear it and the list does not describe how a voice sounds, so offer two or three by id and let the user listen (the Voice Team tab of Voice Settings has a play button beside each) and choose.
- `GET $B/api/mcbeak/settings` returns the settings in effect and the file's `text`; `PUT` takes `{"settings": {...}}` or `{"text": "..."}`. A refused change comes back with the reason.

The team and settings are the user's. Read them freely; change them on their word, and show the change you are about to make.

## Asking, and working together

- By voice, the user just speaks. From a terminal, `mcbeak --cli <member> "<prompt>"` sends one member one prompt as text.
- A job for the whole team: "Hey team, work together to ..." by voice, or `mcbeak project "..."`. One member leads: it plans the parts in steps, each member does its part, later steps are given the earlier work, and the lead reviews and delivers. The lead is named in the sentence itself, spoken or typed: `mcbeak project "write the release notes, with Claude leading"`. There is no REST route that starts a job. During a job, "Hey team, skip Codex" stops waiting for a member, and a new instruction to the team is added to the job.
- A member that has the Guaardvark MCP server can use every skill in this pack inside a job, which is how a team job renders a picture or a clip. The plain Guaardvark member answers from chat and renders nothing.
- What is said while a member works is queued and asked next; it does not interrupt. `POST $B/api/mcbeak/interrupt` (or Esc on the Voice Team page, or `mcbeak --interrupt`) stops whoever is working.
- `GET $B/api/mcbeak/live?since=<n>` returns what the listener is doing and what was said since event `n`: who is thinking, who is speaking, a job's lead, parts and progress. `mcbeak transcript` writes a session out as a who-said-what script.

The write routes and `/live` answer only on the machine itself (403 elsewhere).

## Rules

- The microphone is the line. Opening it, and adding a member with wide permissions, each need the user's word.
- Say which members are cloud assistants when the user asks what stays local.
- A team job runs every member's own tools with that member's permissions. State who will take part before starting one, and do not start a job that renders while another render holds the GPU.
- Report a member that did not answer as that, with the reason the status gives (`missing_program`, no reply in time). Do not answer for it.
