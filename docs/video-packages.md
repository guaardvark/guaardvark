# Video packages

A video package is a zip that holds everything a VarkVid video needs: the script, the pictures, the clips and the music. Guaardvark opens it, checks it, and renders it on your own computer. A person or an AI model can write one.

A package only says what the video contains. It never holds code, and nothing in it is fetched from the internet.

## Use one

- **On the VarkVid page:** press **Open a package** on the Plan card, or drop the zip on it. The shots appear as a plan. Look them over, then press **Approve and render**.
- **In a terminal:** `guaardvark varkvid open my-video.video.zip`
- **Make one from a video you have:** press **Save as package** beside a finished video or on the Plan card, or run `guaardvark varkvid pack <run>`.

## What is in the zip

```text
my-video.video.zip
├── video.json        the only required file
└── assets/           pictures, clips, music
```

```json
{
  "format": "video-package",
  "version": 1,
  "title": "Sharpen your mower blade",
  "shapes": ["wide", "tall"],
  "style": "motivation",
  "music": "auto",
  "voice": {"like": "warm female narrator", "prefer": ["kokoro:af_heart"]},
  "banner": {"left": "YOUR SHOP NAME", "right": "yourwebsite.com"},
  "say_as": {"Nguyen": "win"},
  "shots": [
    {"layout": "picture", "heading": "A dull blade tears the grass", "say": "If the tips of your lawn look brown, check the blade first.", "picture": {"wide": "assets/lawn-wide.jpg", "tall": "assets/lawn-tall.jpg"}},
    {"layout": "steps", "heading": "Before you touch the blade", "items": ["Pull the spark plug wire", "Tip the mower over", "Block the blade"], "say": "Pull the spark plug wire, tip the mower over, and block the blade so it can't turn."},
    {"layout": "clip", "heading": "File along the edge", "say": "Follow the factory angle.", "clip": "assets/filing.mp4", "hold": 2},
    {"layout": "closing", "heading": "Sharp blade, green lawn", "say": "Check the balance, and you're done."}
  ]
}
```

`say` is what the narrator reads, word for word, and what the captions show. `heading` and `items` are what is on screen. A package may hold a `prompt` instead of `shots`; it then fills the Brief card and the local AI model writes the script.

## Shots

Up to 16. Every shot needs `layout` and `say`.

| `layout` | On screen | Limits |
|---|---|---|
| `title` | `heading`, `kicker` (small line above) | 70, 34 characters |
| `statement` | `heading` | 110 |
| `list` | `heading`, `items` | 60; 2 to 5 items of 58 |
| `steps` | `heading`, `items` | 60; 2 to 4 items of 44 |
| `compare` | `left` and `right`, each `{"title", "items"}` | title 22; 1 to 3 items of 40 |
| `quote` | `heading`, `attribution` | 150, 50 |
| `stat` | `value`, `label`, `kicker` | 12, 70, 34 |
| `chart` | `heading`, `bars` as `[{"label", "value"}]` | 60; 2 to 6 bars |
| `picture` | `picture`, `heading` | 70 |
| `clip` | `clip`, `heading` | 70; the clip plays without its own sound |
| `machine` | `heading`, and the inside of a PC in 3D (below) | 60; up to 9 parts |
| `closing` | `heading`, `action` (small line below) | 70, 46 |

Any shot can also have `hold`, extra seconds to stay on it, and `highlight`, words of the heading to color.

### The inside of a PC

A `machine` shot draws a see-through PC. Each part lights up on the word that names it, and energy runs between parts. It needs no picture and no graphics card. Its settings sit under `extensions`, and the package says it needs them with `"requires": ["guaardvark:machine"]`:

```json
{"layout": "machine", "heading": "Where your files wait", "say": "The SSD hands your file to the memory.", "extensions": {"guaardvark": {"parts": ["ssd", "ram"], "view": ["whole", "ram"], "flow": ["ssd>ram"]}}}
```

- `parts`, in the order they light up: `case`, `board`, `cpu`, `cooler`, `ram`, `ssd`, `gpu`, `vram`, `chip`, `psu`, `fans`, `wide_plug`, `small_plug`, `front_panel`, `button`, `card_ports`, `board_ports`, `monitor`, `keyboard`.
- `view`, where the camera goes: any part, or `whole`, `apart`, `together`.
- `flow`, what travels: `ssd>ram`, or with its kind, `cpu>cooler:heat`. Kinds are `data`, `power`, `heat` and `picture`.

The local AI model does not write this shot by itself; a package has to ask for it.

## The whole video

- `shapes`: `wide` (16:9), `tall` (9:16) or both. `picture` and `clip` take one file, or one for each shape.
- `style`: one of the styles on the VarkVid page, such as `badass`, `calm`, `cool`, `inspiration`, `motivation`, `serious` or `suave`.
- `music`: `auto`, `none`, or a sound file in the package.
- `voice`: `prefer` names voices, best first; `like` describes one, so another computer can choose the nearest it has. A package never carries a cloned voice.
- `cast`: voices for a conversation, by speaker. A line then reads `"Ann: Ready? Ben: Yes."`
- `banner`: words that stay across the top, up to 40 characters a side, or a transparent `picture`.
- `say_as`: how names sound, by how they are written.
- `assets`: optional notes on the files, `{"file", "credit", "license"}`. Credits are shown when the package is opened.

## What is refused

Files other than JPG, PNG, WebP, MP4, WebM, MOV, MKV, MP3, WAV, FLAC, OGG, M4A and text; links; paths outside the package; more than 500 files, 200 MB in one file or 500 MB unpacked. The zip itself can be up to 100 MB. The reason names the shot or the file, and nothing is kept.

The exact format is a JSON Schema: `backend/services/varkvid/video-package.schema.json`, also served at `/api/varkvid/packages/schema`.
