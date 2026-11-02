# VarkVid

A couple of sentences become a plan a person approves, and the plan becomes a
narrated video with motion graphics, captions and a music bed, as an MP4 and a
Shotcut project. It needs no GPU.

Off by default. Set `GUAARDVARK_VARKVID=1` in `.env` and restart; the page is at
`/varkvid`. While the flag is unset the page is unlisted and the API answers 404.

| File | What it holds |
|---|---|
| `writer.py` | One model call: brief to reply, held to a JSON schema |
| `plan.py` | The fixed plan shape and the code that repairs any reply |
| `templates.py` | The designed shots; each owns its layout |
| `design.py` | Looks, fonts, text fitting, shapes, backgrounds |
| `icons.py` | Material icons picked from the words on screen |
| `scene.py` | A shot's layers and their timing |
| `mlt.py` | The Shotcut project |
| `voice.py` | Sentence-by-sentence narration: Kokoro, then Piper |
| `captions.py` | Timed phrases, drawn and as SRT |
| `music.py` | Fits a track to the video and lowers it under the voice |
| `render.py` | Plan to video |
| `service.py` | Jobs, run folders, what the page reads |

A run lives in `data/outputs/varkvid/<run>/<shape>/`: `video.mp4`, `captions.srt`
and `project.mlt` with everything it needs beside it, so the folder can move.

Melt must be installed: it comes with Shotcut, or as the `melt` package.

Music is read from `data/varkvid/music/manifest.json`, a list of rows in the
shape `music.py` describes, with the files beside it. A person's own tracks go in
`data/varkvid/music/own/` through the page.
