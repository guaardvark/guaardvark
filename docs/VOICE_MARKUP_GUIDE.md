# Voice markup guide

Tags written into a voiceover script shape how it is read: pauses, emotions, intensity and pacing, and on Chatterbox Turbo sounds such as a laugh or a sigh. The tags are never spoken. The same guide is in Audio Studio, under Voice, as **Markup guide**, and the same markup works in the `generate_speech` MCP tool, `guaardvark audio tts` and the Audio Foundry REST route.

Text in brackets that is not one of the tags below, such as `[sic]` or `[1]`, is read as written. A backslash reads a tag as words: `\[pause 1s]`.

## Pauses

| Markup | What it does |
|---|---|
| `[pause 1.5s]` | Silence of exactly 1.5 seconds. `[pause 500ms]` and `[pause 2]` (seconds) work too, from 0.05 to 30 seconds. `[break 1s]` is the same tag. |
| A blank line | A 0.45 second breath between paragraphs. Next to a pause tag it adds nothing; the tag's length is used. |
| `,` `—` `...` | Inside a sentence, punctuation slows the read the way it would for a person. This is the model's own habit, not exact timing. |

Pauses work with every voice model: Chatterbox Standard, Multilingual and Turbo, and Kokoro.

## Emotions

Chatterbox Standard and Multilingual read these. Wrap words in a tag to read just those words that way: `[angry]Get out![/angry]`. After the closing tag the read goes back to the emotion chosen for the whole script (the Emotion picker, `--emotion` or `emotion`).

| Tag | Also written | Intensity / pacing / variation | How it reads |
|---|---|---|---|
| `[neutral]` | | 0.50 / 0.50 / 0.80 | Chatterbox's own default read |
| `[narration]` | | 0.40 / 0.50 / 0.60 | Even and clear, for narration |
| `[warm]` | | 0.60 / 0.45 / 0.80 | Friendly, conversational |
| `[calm]` | `[soft]`, `[whisper]` | 0.20 / 0.65 / 0.45 | Quiet and steady |
| `[flat]` | | 0.25 / 0.60 / 0.50 | Subdued, little expression |
| `[sad]` | `[somber]` | 0.25 / 0.35 / 0.55 | Softer and slower |
| `[happy]` | `[excited]` | 0.85 / 0.45 / 0.90 | Bright and upbeat |
| `[emphatic]` | | 0.75 / 0.40 / 0.90 | Firm, with stress on the words |
| `[dramatic]` | | 1.00 / 0.30 / 1.00 | Big swings, slower pacing |
| `[angry]` | | 0.90 / 0.50 / 0.80 | Hard and heated |
| `[yell]` | `[shout]`, `[scream]` | 1.00 / 0.50 / 0.60 | The most intense read; its lines end in `!` |

`[tone: sad]` changes everything after it, with no closing tag, until `[tone: reset]` (or `[reset]`). It suits a long script where whole paragraphs share a mood.

`[whisper]` is another name for the calm preset; Chatterbox has no whisper setting of its own.

## Fine-tuning a passage

| Markup | What it does |
|---|---|
| `[intensity 1.3]…[/intensity]` | Intensity (Chatterbox's `exaggeration`) for the wrapped words, 0 to 2. Higher is more animated; above about 1.0 words start to be cut off or slurred, which is why yell stops at 1.0. `[exaggeration 1.3]` is the same. |
| `[pace 0.3]…[/pace]` | Pacing (Chatterbox's `cfg_weight`) for the wrapped words, 0 to 1. Lower is slower and freer; higher stays closer to the reference clip's own pace. `[cfg 0.3]` is the same. |
| `[temperature 0.6]…[/temperature]` | Variation for the wrapped words. Lower reads the same way each time; higher varies more. `[temp 0.6]` is the same. |

The sliders under **Fine-tune delivery** set the same three values for the whole script.

## Reactions (Chatterbox Turbo)

`[laugh]` `[chuckle]` `[sigh]` `[gasp]` `[cough]` `[sniff]` `[clear throat]` `[groan]` `[shush]`

Put one where the sound should happen: `Oh, really? [chuckle] Fine, let's go.` Chatterbox Turbo performs them. It is an optional install (Audio Studio, Manage models, Chatterbox Turbo, 3.0 GB), speaks English only, and clones from a clip longer than 5 seconds. It has no emotion, intensity or pacing controls.

With any other model, reactions are left out of the read and stay in the script, so switching back to Turbo brings them back. The same holds the other way: emotion tags stay in a script read by Turbo or Kokoro, unused.

## Which model does what

| Markup | Chatterbox Standard and Multilingual | Chatterbox Turbo | Kokoro |
|---|---|---|---|
| Pauses and blank lines | Used | Used | Used |
| Emotion, intensity and pacing | Used | Left out of the read | Left out of the read |
| Reactions | Left out of the read | Used | Left out of the read |

## Example

```text
[narration]Welcome back. Before we dive in, take a breath.[/narration]

[calm]Notice how quiet the room gets when everything slows down.[/calm] [pause 1.2s]

[angry]Wait a second, did anyone actually check the sensors before launching?[/angry]

[yell]Shut the valve down right now![/yell] [pause 0.8s]

[sad]We barely made it out in time...[/sad] [sigh]
```

## From an agent or the terminal

```bash
guaardvark audio tts "[calm]Steady now.[/calm] [pause 1s] [angry]Not again![/angry]" --emotion narration --seed 7
```

```bash
curl -s -X POST http://localhost:5000/api/audio-foundry/generate/voice -H 'Content-Type: application/json' -d '{"text": "Oh, really? [chuckle] Fine.", "backend": "chatterbox", "chatterbox_model": "turbo", "async": true}'
```

The MCP tool `generate_speech` takes the script as `text`, with `emotion`, `exaggeration`, `cfg_weight`, `temperature`, `seed` and `chatterbox_model` (`english`, `multilingual` or `turbo`).

## For a long voiceover

- Clone from a clean clip of 10 to 20 seconds of speech with no music or room echo.
- Long scripts are read in pieces of about 220 characters, split at the ends of sentences, all in the same cloned voice.
- Each take records its seed, shown under Technical specs in Audio Studio. **Use this seed** puts it in the Seed box, so the next take starts from the same seed while you change other lines.
