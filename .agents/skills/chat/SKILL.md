---
name: chat
description: >-
  Talk to Guaardvark's own chat from an outside agent: ask it a question that needs the owner's documents, memory, rules and tools, or hold a conversation with it across several turns. Use when the user says ask Guaardvark, what does Guaardvark think, have Guaardvark look into it, or when a question is better answered by the assistant that lives on the machine than by separate tool calls. Works only where the owner switched it on in Settings.
---

# Talking to Guaardvark's chat (MCP `ask_guaardvark`)

Guaardvark has its own assistant: the chat the owner uses in the Studio, running on the local model with their indexed documents, memory, rules and its own tools. `ask_guaardvark` sends it a message and returns its reply.

## It is off until the owner turns it on

The tool is offered only when the owner switched on **Chat with Guaardvark** under Settings → Agents → Outside agents. If `ask_guaardvark` is not in your tool list, read the switches: when `chat` is false, say so and say where it is; when it is true, the owner turned it on after you connected, and reconnecting brings the tool. `GET ${GUAARDVARK_URL:-http://localhost:5000}/api/settings/outside_agents` shows the three switches. Do not turn one on yourself, by the route or by editing `data/config/mcp.json`; an agent that connected before the switch was turned on sees the tool after it reconnects.

## Use

- `message`: what to say, up to 20000 characters. Write it as you would to a colleague who has the user's files and none of your conversation: include what the user asked and what you already know.
- `session_id`: leave it out to start a conversation. Every answer ends with the session id; pass it back to continue that conversation, so Guaardvark keeps the thread.
- `wait_seconds`: 5 to 100, default 90.

A reply can take a minute or more: the local model may be loading, or a render may hold the GPU. When it is not ready in time the tool says Guaardvark is still writing, and gives the session id. Call again with the same `session_id` and no `message` to read it. Do not send the message again and do not send a new one: a new message stops the turn that is still running.

## What it can and cannot do in these turns

- It answers from the owner's documents and memory and can use its own tools (search, reading files, the System Map and so on).
- A tool that needs the owner's approval is declined, because no one is at the approval card; the reply notes how many were. Ask for the same thing through the matching skill, or tell the user it needs them in the Studio.
- The conversation is saved in the owner's chat history like any other. Say so when the user might not expect it.

## When to use it, and when not

| use `ask_guaardvark` | use the direct tool |
|---|---|
| a question that needs judgment over the user's documents, memory and rules together | one passage from one document: `search_knowledge_base` (the `knowledge` skill) |
| "what does Guaardvark know about this client" | a picture, a clip, a song: the generation skills, which return a job you can follow |
| a second opinion from the model that knows this install | a fact about the install: `inspect_gpu`, `read_logs`, `find_records` |

## Rules

- Present its reply as Guaardvark's answer, not as your own finding, and keep its sources when it gives them.
- One conversation per topic. Reuse the `session_id`; do not start a new session for every turn.
- The switch is the owner's answer for every route in. Without MCP, read `/api/settings/outside_agents` first and go on only when `chat` is true; the same turn is then `POST /api/chat/unified {"session_id": "...", "message": "...", "wait": true, "wait_timeout": 90}`, which answers with `data.response`; a 504 with `still_running: true` means read `GET /api/chat/unified/<session_id>/history` once it is written. The CLI form is `guaardvark ask "..."`.
