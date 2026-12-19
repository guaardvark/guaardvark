---
name: explainer
description: >-
  Make a VarkVid, a narrated motion-graphics explainer video (title cards, lists, steps, comparisons, stats and charts with captions and music), from a brief, an outline, a script or a document in the user's library, rendered on the CPU through Guaardvark. Use when the user asks for an explainer, a narrated video about a topic, a video from their notes or a report, a VarkVid, or wants a planned explainer changed or rendered.
---

# Narrated explainers with Guaardvark (VarkVid)

Read `setup` first if the backend state is unknown. A VarkVid is drawn and narrated on the CPU: no image or video model runs, the GPU stays free, and a box without an NVIDIA card can make one. It is not a clip from a video model (the `video` skill) and not visuals cut to a song (the `music-video` skill).

## What the machine has

There is no MCP tool for this list; read it over REST. `GET ${GUAARDVARK_URL:-http://localhost:5000}/api/varkvid/status` lists the narrator voices (`voices.kokoro`, `voices.piper`, `voices.saved`), the looks (`looks`), the lengths (`lengths`), the music tracks (`tracks`) and the model that writes the plan (`model`). Name a voice, look or track only when it is in that answer. Kokoro ids start with the language and gender: `af_` and `am_` are American female and male, `bf_` and `bm_` British.

## Make one: MCP `generate_varkvid`

- `brief`: the user's own words, up to 20000 characters. A sentence, an outline or a whole script all work. Say who the video is for when the user did.
- `facts`: notes, figures or source text the video may use. A number appears in a stat or a chart only when it is in the brief or the facts, so pass every figure the user gave. Do not add figures of your own.
- `document`: a library document id (from `list_documents`) or its exact filename. With no brief its text is the brief; with a brief it is the facts.
- `seconds`: 30, 60, 90 or 120. Leave it out and the length follows the brief.
- `shape`: `wide` (16:9, the default), `tall` (9:16, for phones) or `both`.
- `look`: `high-tech`, `cool`, `calm`, `badass`, `suave`, `inspiration`, `motivation`, `fun` or `serious`. Leave it out and it is chosen to match the mood.
- `voice`: a Kokoro voice id (`af_heart`, `am_michael`), a Piper voice name, or a saved voice (`clone:<clip>`). `music`: `auto`, `none` or a track id.
- `review` defaults to true: the planner writes the script and shot list and stops. Pass `review: false` only when the user said to just make it.

The call returns a job id (`tooljob_...`) and a run id at once. Poll `get_generation_status(batch_id="tooljob_...")`; `wait_seconds` (up to 50) lets one call wait. While the plan waits for review the status carries the script and a picture of every shot: show both to the user.

## Review, change, render

| the user says | call |
|---|---|
| "looks good, render it" | `render_varkvid(run_id=...)`. `voice`, `music` and `shape` default to what the plan was asked with; pass one only when they asked for a different one |
| "make shot 2 shorter", "add a step about backups" | `revise_varkvid(run_id=..., instruction="<their words>")`. It takes only the instruction (a different look or length is asked for in those words), writes a new run and keeps the old one; use the new run id from then on |
| "just make it" | `generate_varkvid(..., review=false)` or `revise_varkvid(..., review=false)` |

A finished job returns frames from the video and a link to play it. A run that already has a video renders again as a new run. Every run is listed on the Studio's VarkVid page, and `/varkvid?run=<run_id>` opens one plan there for editing by hand.

## Without MCP: REST

```bash
B=${GUAARDVARK_URL:-http://localhost:5000}
curl -s -X POST $B/api/varkvid/make -H 'Content-Type: application/json' -d '{"brief": "How a heat pump moves heat instead of making it, for homeowners", "facts": "", "seconds": 60, "shapes": ["wide"], "review": true}'
```

REST spells two fields differently from the tool: `shapes` is a list (`["wide"]`, `["tall"]` or both) where the tool takes `shape`, and `track` is the tool's `music`. `document`, `look` and `voice` are as above. Without `"review": true` the REST call renders straight away. The answer is 202 with `job_id` and `run_id`. Poll `GET $B/api/tools/jobs/<job_id>?wait_s=30`; the finished job's result carries the plan in `metadata.plan` and, once rendered, the video URLs in `metadata.videos`. Then `POST $B/api/varkvid/runs/<run_id>/render` (optional `voice`, `track`, `shapes`) or `POST $B/api/varkvid/runs/<run_id>/revise {"instruction": "...", "review": true}`. `GET $B/api/varkvid/runs` lists runs, `GET $B/api/varkvid/runs/<run_id>` reads one, and `POST $B/api/varkvid/jobs/<job_id>/stop` stops a job. A 429 `BUSY` means another VarkVid job is running: wait for it.

## Rules

- Show the plan before rendering unless the user said otherwise. A render takes minutes and a wrong script wastes all of them.
- The plan's numbers come from the user. When a stat the user expected is missing, the figure was not in the brief or the facts: ask for it and revise.
- Quote the run id and the job id you were given. Planning done is not rendered; say which.
- To have it made overnight, use the `schedule` skill. A scheduled explainer renders with no review stop, so settle the plan first.
