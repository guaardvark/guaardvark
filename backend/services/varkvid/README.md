# VarkVid

A couple of sentences become a plan a person approves, and the plan becomes a
narrated video with motion graphics, captions and a music bed, as an MP4 and a
Shotcut project. It needs no GPU.

The page is at `/varkvid`, in Studio beside Infographic.

| File | What it holds |
|---|---|
| `writer.py` | One model call through the Director (`director_service.ask`): brief to reply, held to a JSON schema |
| `plan.py` | The fixed plan shape and the code that repairs any reply |
| `templates.py` | The designed shots; each owns its layout |
| `machine.py` | The inside of a PC in 3D: parts that light up and energy that runs between them |
| `design.py` | The named styles as data, fonts, text fitting, shapes |
| `style.py` | Each style's ground, decor and cut between shots |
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

A plan may name speakers: `"cast": {"A": "af_heart", "B": "am_michael"}` beside
its shots, and a narration written `A: A question? B: The answer.` is read as a
conversation, each name by its own voice. The names are not spoken or shown. The
planner writes a cast when the brief asks for a conversation, an interview or two
people talking, and the service gives each speaker a different installed voice;
the Voice and music card lets a person change them. A speaker's voice that the engine reading
the line does not have, and a speaker with no voice, use the render's voice.

## The machine shot

`{"template": "machine", "heading": "Through memory", "parts": ["ram"], "flow": ["ssd>ram"], "view": ["board"]}`
draws a see-through PC in 3D. Each name in `parts` lights on the word of the narration that names it.
`flow` sends energy along the real route between two parts, so `ssd>ram` passes through the processor; add
`:power`, `:heat`, `:data` or `:picture` to choose what it carries. `view` lists the camera's stops: `whole`, a part for
a close look, or `apart` and `together`, where the machine comes apart or goes together. `cores: "6/1"` draws six cores with
one at work, `media` puts a picture on the monitor, and `names` changes what a part is called on screen. The parts, routes and views are
`PARTS`, `_WIRES` and `VIEWS` in `machine.py`. The planner does not write this shot yet, and the page shows it but
cannot edit its parts.

## Styles

A plan's `look` names a style. A style is more than a palette: it picks its own ground, decor, fonts, the way text arrives, the cut between shots and the dress of the captions.

| Style | Ground and decor | How text arrives | Cut | Captions |
|---|---|---|---|---|
| `high-tech` | Ruled grid with traces; HUD brackets, a scan line | Glitches in, rows type on | Glitch bars | Square plate, accent bar |
| `cool` | Neon gradient; turning arcs | Glides in from the side | Slanted swipe | Dark pill |
| `calm` | Soft hills; widening rings | Slow bloom | Crossfade only | Light pill |
| `badass` | Halftone and grain; hard slashes | Slams in and shakes; statements go up word by word as spoken | Double slash | Outlined capitals |
| `suave` | Spotlight and bokeh; hairline frame | Rises from behind a mask | Dip to dark | Plate over a gold rule |
| `inspiration` | Sunrise; turning rays | Blooms | Flash of light | Dark pill |
| `motivation` | Speed lines; chevrons and streaks | Punches in; statements go up word by word as spoken | Chevron | Outlined capitals |
| `fun` | Confetti; a spinning star | Drops and bounces | Growing circle | Light pill |
| `serious` | Slate with hairlines; one rule | Rises | Upright wipe | Square plate, accent bar |

To add a style, add a `Look` to `design.LOOKS`. It may reuse any ground, decor or cut in `style.py`, any entrance in `mlt.layer_rect` and any caption kind in `captions.draw_cue`; a new one of those is a function under the matching name. The planner picks a style through `plan.MOODS`, and the names of the six looks that came before styles still open, through `design.FORMER_LOOKS`.

Melt must be installed: it comes with Shotcut, or as the `melt` package.

Music is read from `data/varkvid/music/manifest.json`, a list of rows in the
shape `music.py` describes, with the files beside it. A person's own tracks go in
`data/varkvid/music/own/` through the page.
