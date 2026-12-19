---
name: schedule
description: >-
  Queue Guaardvark work to run later instead of now: on the night shift, when the machine is left alone at night, or at a set time. Use when the user says schedule, queue for tonight, overnight, on the night shift, at 3am, tomorrow morning or in 2 hours about something to make or run, asks what is scheduled or what runs tonight, wants a scheduled job removed, moved, paused or started now, or wants a running batch paused and resumed later.
---

# Scheduling and the night shift with Guaardvark

The night shift runs saved jobs one after another once its window has opened and nobody is at the machine, so long renders do not take the GPU from the person using it. A job can also be set for a clock time. Scheduled jobs show on the Studio's Jobs page under Scheduled, where they can be reordered, moved or removed.

## Save a job: MCP `schedule_job`

Do not also call the generate tool. This tool saves the job and the scheduler runs it.

- `feature` + `prompt`: what to make and the one text it works from. Features: `image`, `video`, `infographic`, `music` (an instrumental song), `speech`, `varkvid`, `film_crew`, `file`, `csv`, `code`, `research`, `agent_task`.
- `options`: extra arguments for that feature's tool, such as `{"model": "wan22-5b", "duration_s": 5}` for video or `{"seconds": 60}` for music. Use the fields the matching skill documents.
- Or `tool` + `arguments`, to schedule one tool call exactly as that tool takes it: `analyze_website`, `codegen`, `generate_animation`, `generate_bulk_csv`, `generate_csv`, `generate_file`, `generate_image`, `generate_music_video`, `generate_speech`, `generate_varkvid`, `generate_video`, `index_document`, `long_take_step`, `outreach_draft_post`, `render_varkvid`, `revise_varkvid`, `web_search`.
- `when`: `night_shift` (the default) or `at` with `time`: `2026-03-14T06:30`, `in 2 hours`, `tomorrow at 9am`, `18:30`. A clock time without a day is the next time the clock reads it.
- `count`: 1 to 20 separate jobs, all from the same prompt. For jobs that should differ, save one job per prompt.

It returns the job number and says nothing has been made yet. Quote the number.

A `night_shift` job waits for the window and an empty room. An `at` job joins the normal line when its time comes, whoever is at the machine.

## Read and change the schedule: MCP `scheduled_jobs`

Every call takes `action`; `job` is the job number as an integer.

| `action` | use |
|---|---|
| `list` (default) | what is scheduled, the night window, and why the night shift is waiting |
| `remove` with `job` | take a job off the schedule |
| `run_now` with `job` | start it now |
| `pause` with `job` | keep it listed with no time |
| `move` with `job` and `when` | `when: "at"` with `time` (as in `schedule_job`) for another time; `when: "night_shift"` to put it back on the night shift |

## Pause and resume a batch that is already running

A video batch can be held without losing it. Job ids are `<kind>:<id>` as `GET $B/api/jobs` lists them (`GET $B/api/jobs/active` for what is running now).

- `POST $B/api/jobs/<job id>/pause` holds a video batch after the clip in progress finishes, or holds a scheduled job.
- `POST $B/api/jobs/<job id>/resume` lets it run again: it goes to the back of the line and renders the clips it has not finished.

Both answer 200 either way; read `paused` or `resumed` in the body, and when it is false relay `reason`, since not every kind of job can be paused. `B=${GUAARDVARK_URL:-http://localhost:5000}`.

## Without MCP: REST

`B=${GUAARDVARK_URL:-http://localhost:5000}`.

```bash
curl -s -X POST $B/api/night-shift/jobs -H 'Content-Type: application/json' -d '{"feature": "video", "prompt": "a red kite over a grey sea, slow pan", "options": {"model": "wan22-5b", "duration_s": 5}, "when": "night_shift"}'
```

`"when": "at"` takes `"at"` as an ISO date and time (local time when it carries no zone). `GET $B/api/night-shift/status` reports the window (`window.start`, `window.end`), whether it is open (`in_window`), who is at the machine (`presence`), why the shift is waiting (`hold`), and the jobs `waiting`, `at` a set time and `held`. `GET $B/api/night-shift/kinds` lists every feature with the options it takes. `POST $B/api/night-shift/jobs/<n>/schedule {"when": "now" | "hold" | "night_shift" | "at", "at": "..."}` moves one job and `DELETE $B/api/night-shift/jobs/<n>` removes it.

## Rules

- Scheduled is not started and not done. Say "saved as job N for tonight", never "rendering".
- Scheduling is not approval. A scheduled music video still stops at its approval gate and a scheduled Film Crew production at casting, and nothing scheduled trains on a face, downloads a model or posts.
- An explainer is the exception to know: `feature: "varkvid"` plans and renders in one job with no stop for review. When the user wants to see the plan first, make it now with `generate_varkvid` (review), get their yes, and schedule `tool: "render_varkvid"` with `arguments: {"run_id": "..."}`. Scheduling `tool: "generate_varkvid"` without `"review": false` in its arguments only writes the plan.
- A long take works the same way: plan and keyframes now, the user's yes, then `tool: "long_take_step"` with `arguments: {"take_id": "...", "action": "render"}`. The job is followed until the take is rendered.
- When the user asks why nothing ran overnight, read `scheduled_jobs` (or `/status`) and report its reason: the window was closed, someone was at the machine, or the shift is paused. Do not guess.
- The night window and the pause of the whole shift are the user's settings. Do not change them unasked.
