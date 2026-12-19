---
name: rules
description: >-
  Read, add and change the rules Guaardvark's chat follows (standing instructions at system, project, client or user level, and slash-command prompts), and bracket a chat as a lesson so what it taught is kept as a memory. Use when the user says always do this, never do that, from now on, add a rule, make a command for this prompt, show me the rules, or wants a session saved as a lesson.
---

# Rules and lessons in Guaardvark (REST)

`B=${GUAARDVARK_URL:-http://localhost:5000}`. A rule is text Guaardvark's chat is given on every turn it applies to. A memory (the `knowledge` skill, `save_memory`) is a fact it can recall. "Always answer in metric" is a rule; "the client's fiscal year starts in July" is a memory. Pick the right one, and say which you used.

## Read

`GET $B/api/rules` returns the rules as a list. Filter with `?level=`, `?type=`, `?is_active=true`, `?project_id=`; page with `?page=` and `?per_page=`. `GET $B/api/rules/<id>` reads one. `guaardvark rules list` prints them, and `guaardvark rules export` writes them all to a JSON file.

Read the rules before adding one: a rule that repeats or contradicts an existing one makes chat worse, not better. Change the existing rule instead.

## Add or change

```bash
curl -s -X POST $B/api/rules -H 'Content-Type: application/json' -d '{"name": "Metric units", "rule_text": "Give measurements in metric units.", "level": "USER_GLOBAL", "is_active": true}'
```

- `name` and `rule_text` are required. Write `rule_text` as one plain instruction with its condition, in the words you would want to be given.
- `level` says where it applies: `SYSTEM` (every chat), `PROJECT` (chats in a project; send `project_id`, or link it with the `workspace` skill), `CLIENT`, `USER_GLOBAL`, `USER_SPECIFIC`, `PROMPT` (the default: a saved prompt, not a standing rule) or `LEARNED` (written by Guaardvark from experience).
- Send `level` for anything meant to apply on its own: left out, it is `PROMPT`, a saved prompt that waits to be called. Leave `type` out (it defaults to `PROMPT_TEMPLATE`, which standing rules use too). `command_label` gives a saved prompt a slash command. `description`, `target_models` and `is_active` are optional.
- `PUT $B/api/rules/<id>` changes any of `name`, `level`, `type`, `command_label`, `rule_text`, `description`, `target_models`, `is_active`, `project_id`; a `command_label` another rule already has answers 409. `{"is_active": false}` switches one off without deleting it, which is the safer way to test whether a rule is the cause of something.

## Lessons

A lesson brackets a stretch of a chat: when it ends, Guaardvark distills what was taught into a summary and a memory.

- `POST $B/api/lessons/start {"session_id": "<chat session>", "title": "How we name export files"}` opens one for that chat session. `GET $B/api/lessons/active?session_id=<chat session>` says whether one is open.
- `POST $B/api/lessons/<lesson_id>/end` closes it, runs the distillation and returns the summary and the id of the memory it saved. `GET $B/api/lessons/<lesson_id>` reads it.

## Rules

- A rule changes how the user's assistant behaves in every chat it reaches. Show the exact text and the level before saving. "From now on, always ..." is the user asking for the rule; what still needs their eye is your wording of it.
- `SYSTEM` and `LEARNED` rules are Guaardvark's own ground: read them, and change one only when the user names it.
- `DELETE $B/api/rules/<id>` removes one rule; `DELETE $B/api/rules/learned` removes every learned rule at once. Neither can be undone. Offer switching off first, and export before a bulk delete.
