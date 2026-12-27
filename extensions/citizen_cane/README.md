# Citizen Cane

Editing styles as data for Guaardvark: each style says how a video is cut, framed, lettered, graded, mixed and exported, and the pack turns a style plus footage into an editable Shotcut project and a finished MP4.

## Layout

| Path | What |
|---|---|
| `schema/gx.style-1.schema.json` | The `gx.style/1` format. Top-level keys are the stock Video Editor's StyleRecipe, so its loader reads a style file as it is; the `gx_style` block holds pacing, camera, transitions, graphics, captions, look, audio, export, rules and provenance. |
| `styles/*.json` | One file per style. The file name is the style id. |
| `moves/catalog.json` | Every named move a style may use (transitions, filters, graphics, animations, camera, edit moves) and where each one is implemented today. |
| `assets/` | Fonts with their license files, sounds, later LUTs and our own Lottie art. |
| `ledger/ledger.json` | One row per asset, dependency and outside tool: license, source, sha256, whether it may ship. |
| `schema/gx.edit-1.schema.json` | The `gx.edit/1` format: the content of one video (shots, framing, words, hit times, sting cues). |
| `cane/` | Loading and checking styles, edits and the ledger; `cane/timeline.py` (a style and an edit resolved to whole frames, read by both outputs), `cane/render.py` (the direct renderer). |
| `examples/sample.edit.json` | A five-second edit of generated test patterns that uses every move the renderer has; `tools/sample.py` writes its footage to `examples/media/`. |
| `cane/moves/` | The moves library on skia-python: `lettering.py` (block, starburst, badge, stamp, price slash, fast-forward badge) and `motion.py` (pop, slam, spin, punch-in, shake, white flash). The catalog's `impl` names each function. |
| `cane/service.py` | What the pack does, as plain functions: list styles, check an edit, render, write a Shotcut project, do both at once (`full`), arrange footage into a cut. The tools, the job runner and Guaardvark's API all call these. Its second half is the sidecar's client (`submit`, `job`, `jobs`, `cancel`, `remove`, `about`, `ensure_running`), standard library only. |
| `cane/config.py` | Programs, output directory, readable folders and port, from the environment (`CANE_*`). |
| `cane/server.py`, `cane/jobs.py`, `cane/job_run.py` | The sidecar: a local HTTP service (standard library only) and its job table. Each job is its own process with its own folder, and a job cut off by a restart of the service runs again. |
| `cane/arrange.py`, `tools/cut.py` | The arranger: footage (a finished Long Take, a folder or a list of clips, with or without a song) and a style become a checked edit and a plan in plain sentences. `tools/cut.py` is the command line for any source. |
| `extension.json`, `api/`, `plugin/` | What Guaardvark loads: the manifest, the `/api/cane` blueprint, and the sidecar's plugin manifest with `start.sh`, `stop.sh` and `install.sh`. |
| `tools/check.py` | The build check. |
| `tools/dist.py` | A clean copy of the committed pack under `dist/`: private notes dropped, machine paths cut to file names, and the copy refused when anything in it still names a private path. |
| `tools/golden.py` | Renders the sample edit and compares every frame with `examples/sample.golden.json`; `--update` records a new reference after a change that is meant to move pixels. |
| `tools/render.py` | Render an edit in a style to MP4, and optionally each overlay as a full-frame RGBA clip (MOV, PNG codec) for the Shotcut project. |
| `cane/mlt.py`, `tools/project.py` | The editable Shotcut project: shots on V1 with the punch-in as Size, Position & Rotate keyframes, lettering as RGBA clip tracks, flashes, bed and stings, the style's limiter. `--render` renders it with melt (`CANE_MELT`, else the first one `cane/config.py` finds; 7.41.0 and 7.36.1 gave the identical picture). |
| `cane/takes.py`, `tools/takes.py` | Takes: every scene rendered several times overnight, one Guaardvark night-shift job per take with its own seed, checked before queueing and recorded in a manifest. |
| `cane/bin.py`, `cane/beats.py`, `tools/bin.py` | Bin to Shotcut: a song and a folder of takes become an edit whose cuts sit on the song's bar lines, and through the project writer a Shotcut project. `beats.py` finds the beats and bars with librosa. |
| `tools/compare.py` | Reference vs render: side-by-side contact sheet, per-frame difference, SSIM/PSNR, and `distance()` from Guaardvark's measure engine (`tools/measure.py`, run under the backend Python of the Guaardvark folder in `GUAARDVARK_ROOT`). |
| `shots/shotbook.json`, `shots/models.json`, `cane/shots/`, `tools/shot.py` | The shot book (cinematography recipes with subject slots) and the shot writer: an idea plus a recipe becomes a full-length prompt for Z-Image Turbo, MOSS-Image or Wan 2.2, counted with that model's own tokenizer. See `shots/README.md`. |

## In Guaardvark

The pack ships inside Guaardvark as `extensions/citizen_cane`; `extension.json` makes Guaardvark load it at start. The Video Editor's Cut card is its page. Its render dependencies are installed with Install on the Plugins page, or `bash plugin/scripts/install.sh`.

`GUAARDVARK_ROOT` below is the Guaardvark folder the pack sits in; the tools that need its backend Python or its model files stop and name the variable when it is not set.

- The backend mounts `/api/cane`. Styles, schemas and `POST /api/cane/check` run inside the backend and need only `jsonschema`; they work with the sidecar stopped.
- Rendering needs skia and a newer numpy than the backend has, so `/api/cane/jobs` goes to the sidecar: plugin `citizen_cane`, port 8208, off until started from the Plugins page. It runs under the pack's own `.venv`, which `plugin/scripts/install.sh` or the Install button on the Plugins page creates: it needs Python 3.12, 3.13 or 3.14 with the `venv` module (`CANE_PYTHON` names one), or `uv`.
- Inside Guaardvark, jobs write to `data/outputs/videos/citizen-cane/<job id>/`, and an edit may only name footage under Guaardvark's folder, the pack's `examples/` or that output folder (`CANE_MEDIA_ROOTS` changes the list).

```bash
bash plugin/scripts/start.sh                      # on its own: port 8208, jobs in out/jobs/
curl -s localhost:8208/styles
curl -s -H 'Content-Type: application/json' -d '{"kind": "render", "edit": {...}}' localhost:8208/jobs
curl -s localhost:8208/jobs/<id>                  # queued, running (with progress), done, failed, cancelled, interrupted
curl -s 'localhost:8208/jobs/<id>?wait_s=20'      # the same, held until the status or stage changes
curl -s -X DELETE localhost:8208/jobs/<id>        # a finished job's folder, and those of the jobs made from it
bash plugin/scripts/stop.sh                       # this port's service only; a render it cuts off runs again at the next start
```

A job on an edit is `{"kind": "render" | "project" | "full", "edit": {...}}` with optional `style`, `export`, `alpha_clips`, `melt_render` and `workers`; `full` makes the MP4 and the Shotcut project of the same cut in one folder. A bad edit is refused at once with every problem listed. An arrange job is `{"kind": "arrange", "source": {...}, "style": "<id>", "options": {...}}`: it ends as `done` with the arranger's plan (the sentences, the cut list, every problem, and the edit when the plan is ok), and `{"kind": "full", "from": "<arrange job id>"}` renders that cut. Any job may carry `title` and `notify`, an `http://` address on this machine that is sent the job's status and progress as it moves. The service listens on 127.0.0.1 only, answers only requests whose Host header names this machine, and takes `application/json` only. A second sidecar may run on another port (`CANE_PORT`) with its own jobs folder (`CANE_OUT`). Still to come: the page, the footer row and library entry for a render, and the chat and MCP tools.

## Check

```bash
"$GUAARDVARK_ROOT"/backend/venv/bin/python tools/check.py            # errors fail; "review" ledger rows warn
"$GUAARDVARK_ROOT"/backend/venv/bin/python tools/check.py --release  # every asset a style uses must be ship = yes
```

The check fails on:
- a schema error, including a misspelled key;
- a move missing from the catalog, or used as the wrong kind;
- transition shares that don't sum to 1;
- base palette names the stock Video Editor doesn't know;
- a referenced font, sound or LUT missing under `assets/`;
- an export default that isn't a preset;
- a style without the dead-air rule;
- an asset without a ledger row, an asset whose sha256 changed, or a missing license file;
- an example edit with a misspelled key, or a preset, sting cue or export the style doesn't have.

The check needs only `jsonschema`, so it runs under Guaardvark's backend Python. Styles, edits, the timeline and the motion curves import without skia; only `cane/render.py`, `cane/mlt.py` and `cane/moves/lettering.py` need the render dependencies.

## Tests

```bash
"$GUAARDVARK_ROOT"/backend/venv/bin/python -m pytest -q -p no:cacheprovider tests   # every module; about a minute
.venv/bin/python tools/golden.py                                                    # the sample render, frame by frame
```

The tests run under Guaardvark's backend Python (pytest, jsonschema, flask, transformers) and go through the real code: nothing is mocked to pass.

| File | What it exercises |
|---|---|
| `test_style.py`, `test_edit_timeline.py`, `test_motion.py` | Style, edit and ledger checks against the real files, the timeline's frame arithmetic, the motion curves. |
| `test_shots.py`, `test_tokens.py` | The shot book and writer, every recipe composed for Z-Image Turbo and Wan 2.2, and the three token counters, with the models' own tokenizers from the Guaardvark checkout. |
| `test_config.py` | The `CANE_*` environment: output folder, readable folders, programs, host and port. |
| `test_jobs.py` | The job table with real job processes: failed, cancelled while waiting, run again after a restart, interrupted after the second, removed with the jobs made from it, and what `notify` is sent. |
| `test_server.py` | The sidecar started with `python -m cane.server` on a free port and called over HTTP: every route, what it refuses (non-JSON, oversized, a Host header that is not this machine), jobs queued, running with progress, done, failed, cancelled and interrupted, a service killed and started again mid-render, a second copy on the same jobs folder, and `plugin/scripts/stop.sh` beside a second service. |
| `test_api.py` | The `/api/cane` blueprint on a real Flask app, bound as Guaardvark's loader binds it, against that sidecar and against a stopped one. |
| `test_service.py` | Listing and checking; `render()`, `project()`, `full()` and a whole job process on small frames; the sidecar's client against a real sidecar and against nothing. |
| `test_arrange.py` | The arranger on generated clips and on scratch copies of Long Take records: cuts on the joins and on bar lines, the frame kept or chosen, every refusal as a sentence, and a rendered take checked frame by frame. |
| `test_dist.py` | The clean copy built from scratch git repositories: what is dropped and rewritten, every way a private path can hide, the source names kept as digests and refused by the copy's own code; and the import and version checks of `tools/check.py`. |
| `test_lettering.py`, `test_render.py` | Every graphic built and read back as pixels; decoding, single frames, the frame pipeline, the mix (loudness, peak, cues, fades), the mux and the alpha clips, at 180x320. |
| `test_takes.py` | The takes plan (seeds, names, routes, settings, every refusal at once) and queueing against a stand-in Guaardvark that records what it receives. |
| `test_bin.py` | Bin to Shotcut: bar-aligned placement, no reuse before every take is used, pins, slowing short takes, a deterministic seed, the beat finder on a synthetic click track, and the tool end to end. |
| `test_mlt.py` | The Shotcut project parsed back (tracks, in and out points, keyframes, flashes, audio), then loaded and rendered by each installed melt and compared with the direct render. |

Tests marked `render` need skia, which the backend Python lacks, and the pack's `.venv` has no pytest. So `test_render_bridge.py` runs them in the pack's Python (`CANE_TEST_PYTHON`, `.venv`, or the main checkout's `.venv` from a worktree) with the backend's pytest on the end of its path; the run prints their count on its own line. Nothing is installed. Without such a Python they skip, as do the melt tests without melt, the tokenizer tests without the model files, and everything that needs footage without ffmpeg. The sidecar tests use a free port and a temporary jobs folder, never 8208.

## Render

```bash
bash plugin/scripts/install.sh                                           # .venv with skia-python, uharfbuzz, numpy, jsonschema
.venv/bin/python tools/render.py EDIT.json [--export short-1080p30] [--alpha-clips] [--out DIR]
.venv/bin/python tools/project.py EDIT.json [--export short-1080p30] [--render] [--out DIR]
.venv/bin/python tools/compare.py REFERENCE.mp4 RENDER.mp4 OUT_DIR
.venv/bin/python tools/golden.py [--update]
```

`render.py` and `project.py` check the edit against its style before any frame is drawn and list every problem at once: unknown keys, presets, cues or exports, and files that don't exist. File paths in an edit may be relative to the edit file.

The direct render is repeatable: the same edit gives the same frames, bit for bit, at any worker count. melt is not: six renders of one project gave three slightly different pictures (about 63 dB PSNR apart), so compare a melt render with `tools/compare.py`, not by hash.

MLT details, checked against melt 7.41.0 and 7.36.1: a producer's own `in` adds to the playlist entry's `in`, so producers carry none; `avformat-novalidate` producers drew neither RGBA clips nor most shots, so producers use `avformat`; with V1's blend disabled every track above it vanished; affine keys are evaluated at the producer's position, counted from the filter's `in`; `$=` on the first of two keys eases exactly as smoothstep.

An edit holds the content (shots, framing, words, hit times, sting cues); the style holds the look. Overlays name a style preset and carry only what differs from it. ffmpeg runs as its own program (`CANE_FFMPEG`).

## Takes

Render each scene several times while the machine is free and pick afterwards. A take file lists the scenes (an id, a prompt, and a start image for image-to-video) and how many takes each gets; `tools/takes.py` turns it into one night-shift job per take, each with its own seed in its name, so the Jobs page orders them per take and a keeper can be rendered again exactly. Guaardvark only reads a held job's request when it releases it, so the tool checks every scene first (model on this machine, start images present, ids unique) and lists all the problems at once.

```bash
python3 tools/takes.py scenes.takes.json                    # the plan only
python3 tools/takes.py scenes.takes.json --submit --env-file "$GUAARDVARK_ROOT"/.env
```

The manifest in `out/takes/` holds each take's task id, seed and exact request. The finished clips go into `tools/bin.py` as a folder of takes.

## Bin to Shotcut

```bash
.venv/bin/python tools/bin.py SONG TAKES_DIR -o OUT_DIR [--style walkthrough] [--bars-per-cut 2] [--pins pins.json] [--seed 0] [--render]
```

A first cut of a music video to finish by hand in Shotcut. It writes `OUT_DIR/bin.edit.json` (a `gx.edit/1` edit, checked like any other), `OUT_DIR/beats.json`, `OUT_DIR/plan.json` (the cut in sentences, with every problem) and `OUT_DIR/project.mlt`; `--render` adds `project_melt.mp4`. The cut is made by the arranger, and `tools/cut.py` is the same call for any footage:

```bash
.venv/bin/python tools/cut.py --source long_take:ID|latest|PATH --style walkthrough -o OUT_DIR [--check]
.venv/bin/python tools/cut.py --source folder:DIR [--song SONG] --style walkthrough -o OUT_DIR [--bars-per-cut 2] [--pins pins.json] [--seed 0]
.venv/bin/python tools/cut.py --source files:A.mp4,B.mp4 [--song SONG] --style walkthrough -o OUT_DIR [--frame source|PRESET]
```

It writes `OUT_DIR/edit.json`, ready for `tools/render.py` and `tools/project.py`, and `OUT_DIR/plan.json`; `--check` prints the plan as a person reads it. A finished Long Take is cut on its joins at its own size and rate with its song under it; a Long Take id is looked up in `--takes`, else `CANE_LONG_TAKES`, else `long_shots/` under the output folder of the Guaardvark in `GUAARDVARK_ROOT`.

- Takes are the video files directly in `TAKES_DIR`; subfolders are not read. The song is the audio bed and the takes' own sound is off.
- Cuts sit on the song's bar lines, `--bars-per-cut` bars apart. Every take is used once, in an order set by `--seed`, before any is used again; within a round a slot gets the first unused take long enough to fill it.
- A take that cannot reach the end of its slot ends on the last bar line it reaches and the next take starts there. One up to 4 % short is slowed to fit instead (`MAX_SLOW` in `cane/bin.py`, with the clips it was set against). Takes shorter than one bar are left out and named in the tool's output.
- `--pins` is a JSON object of take file name to song time in seconds, `{"verse1.mp4": 12.5}`, for lip-synced takes: each starts on exactly that frame, is never slowed, and is not used anywhere else.
- The frame size and rate are the style's export preset (`--export` picks another). `walkthrough` is the default because it is plain hard cuts on 1920x1080 with no camera move; there is no music-video style yet.

librosa is in Guaardvark's backend Python and skia in the pack's `.venv`, so the tool runs the half its own Python lacks under the other one: `CANE_BEATS_PYTHON` (default `$GUAARDVARK_ROOT/backend/venv/bin/python`) for the beats, `CANE_PACK_PYTHON` (default `.venv/bin/python`) for the project. `--beats beats.json` reuses an earlier analysis. Bars are four beats; the downbeat is the beat where bass hits and chord changes fall most often.

## Styles

| Style | Family | State |
|---|---|---|
| `car-wash-infomercial` | house | authored from the 11-06 car wash build (fx.py, wash.py, specs.py) |
| `walkthrough` | house | authored from the EP04 re-shoot tooling (zoom.py, tighten.py, the dead-air gate) |
| `hybrid-proof` | house | authored for result-first Shorts and chart-led long videos: white and gold block lettering, 1080p30 in both shapes, no stings |

The other 20 on the starting list come after the moves library and the Shotcut writer exist (plan steps 2-7).

## License rules

Bundle only permissive pieces (MIT, BSD, Apache, ISC, OFL fonts with their license file). MLT/melt, ffmpeg, frei0r and Shotcut run as separate programs and are never linked or bundled. Never in the pack: Remotion, python-lottie, LottieFiles content, OpenShot masks and titles, unlicensed repos, third-party LUT packs, template datasets. Styles measured from other people's films stay on this machine; a shipped style comes from the owner's own work.

The stings in `assets/stings/` are computed by `tools/stings.py` from tones, seeded noise and envelopes; no recording, sample or model is read, so they ship under the pack's own license. `tools/stings.py --check` says whether the files are still what the script makes. A crowd "ooh" and a splash are better recorded than computed, so the car wash style has no `crowd` or `water` cue until those recordings exist.

## Tools

The pack runs these as separate programs and installs none of them. Versions it was last run against, on 2026-12-23:
- Python 3.12.16 for the pack's `.venv`; the pinned packages install under 3.12, 3.13 and 3.14.
- ffmpeg and ffprobe 8.1.2, from PATH (`CANE_FFMPEG`, `CANE_FFPROBE`).
- Shotcut 26.11.15 with its melt 7.43.0, from the snap: `/snap/bin/shotcut` and `/snap/shotcut/current/melt`.

melt is `CANE_MELT`, else the first found of: `melt` on PATH, `/snap/shotcut/current/melt`, `/snap/bin/shotcut.melt`, Flatpak's melt when it starts outside its sandbox, the newest portable build under `~/Applications/shotcut-*/Shotcut.app/`, the macOS app. Shotcut is found the same way, with `CANE_SHOTCUT` first. The sidecar's `/health` says which programs it found.
