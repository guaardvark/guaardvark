# Shot book

`shotbook.json` holds shot recipes: ways of building a frame, distilled from celebrated cinematography and written as technique, not as references. Each recipe gives the lens, camera height and angle, shot size, composition and focus; key, fill, rim and practical light and the hour; atmosphere; color grade; texture; and for video the camera move, the subject's motion, what the world does and the pace. It also states the story the frame tells, the known failure modes with their fix, and five slots that take any original character and place:

| Slot | Holds |
|---|---|
| `subject` | who: count, age range, build, skin tone and heritage, hair, face |
| `wardrobe` | each garment and material, jewelry, piercings, tattoos as ornamental line-work |
| `setting` | where, with the details that place it |
| `action` | orientation, weight, what each hand does, where the eyes go |
| `detail` | the one thing the eye lands on after the face |

Every recipe carries a worked `defaults` set of original characters.

**`sources` is private.** It names the films and cinematographers a technique was studied from. The writer never passes it to an LLM or a prompt, and refuses any prompt that contains a name from any sources note (`tools/shot.py terms` lists them) or a phrase like "in the style of". A clean copy of the pack carries no sources notes: its book keeps each name as a sha256 digest, so the writer there refuses the same prompts and `tools/shot.py terms` prints only how many names it holds.

`models.json` says how each target model reads a prompt: its tokenizer, the most it encodes and the evidence for that number, the length the writer aims for, and the house rules for its prose.

| Model | Tokenizer | Encodes | Writer target |
|---|---|---|---|
| Z-Image Turbo | Qwen3, chat template counted | 1024 (Guaardvark's cap; the rest is dropped silently) | 480-900 |
| MOSS-Image | Qwen3.5 in ComfyUI's MOSS template | everything (ComfyUI does not truncate) | 420-820 |
| Wan 2.2 I2V / T2V | UMT5 SentencePiece + end token | everything in ComfyUI; trained at 512 | 110-260 / 220-420, with 70 kept for Guaardvark's cinematic suffix |

## Writer

```bash
PY="$GUAARDVARK_ROOT/backend/venv/bin/python"
"$PY" tools/shot.py list
"$PY" tools/shot.py write neon-rain-standoff --model zimage-turbo --aspect portrait --idea "a retro-cyberpunk couple who run this street"
"$PY" tools/shot.py write trunk-shot --model moss-image --no-llm
"$PY" tools/shot.py count --model wan22-i2v "the camera pushes in"
"$PY" tools/shot.py write slow-push-stare --model wan22-i2v --slots still.json
"$PY" tools/shot.py check
"$PY" tools/shot.py unload
```

The writer runs under Guaardvark's backend Python, which has the tokenizers' libraries; `GUAARDVARK_ROOT` is the Guaardvark folder. The first `write` drafts with the LLM (`gemma4:12b` through Ollama); `--no-llm` composes the prompt without one. `--slots still.json` writes motion for a still that already exists: the slots describe what the still shows. `unload` sets the LLM's keep-alive to 0 before a render.

`write` fills the slots from the idea, has the LLM draft the prose under the model's rules, counts it with the model's own tokenizer and checks it; a draft that misses gets up to two revisions, then loses only its offending sentences, and the plain composed prompt is the last resort. Exit code 2 means the prompt still has problems.

Casting: `shotbook.json` also holds a private `cast_avoid` list (global and per recipe) of looks that, in that kind of shot, redraw a famous person or character; the slot filler is told to steer clear of them. When an idea names no heritage, the filler is offered three drawn from the idea's hash (left alone it cast 28 of 52 test subjects as East Asian or Korean).

Checks: length against the model's budget and target; negation words on models that draw every noun (Z-Image); source names and borrowed-style phrases; text, logo and brand words; religious imagery; retired subjects (dragons, foxes, lighthouses, sailboats, fantasy creatures); likeness words; quality tags; parentheses on UMT5, which ComfyUI reads as prompt weights.

Each tokenizer path is its own variable (`CANE_ZIMAGE_TOKENIZER`, `CANE_MOSS_TOKENIZER`, `CANE_UMT5_FILE`), falling back to its place in the Guaardvark folder named by `GUAARDVARK_ROOT`; with neither set the writer stops and names the variable. The LLM is `CANE_SHOT_LLM` (default `gemma4:12b`) at `CANE_OLLAMA_URL`. Inside Guaardvark (`GUAARDVARK_ROOT` set and `CANE_OLLAMA_URL` not), the writer plans and writes through Guaardvark's Director, `backend/services/director_service.py`, which describes each person once and holds the reply to a fixed form; on its own it asks Ollama itself.

## What the first tests showed (2026-11-13, 124 stills, 9 clips)

- Length pays: on one concept and three seeds per model, ~80-token prompts drew lettering into tattoos (Z-Image) and signs (MOSS) on 6/6 images and fell back to default faces; the writer's ~500-600-token prompts drew neither on 12/12 and put the recipe's camera and light in the frame. ~950-1000 tokens added detail but no further fix.
- MOSS-Image (85 steps, cfg 5.5) follows the light and staging of a recipe far more often than Z-Image Turbo (top light that hides the eyes 2/2, back-to-camera walks, strobe freezes); Z-Image is steadier on faces and falls back to soft frontal light unless the light is named early (now a Z-Image rule).
- Wan 2.2 image-to-video does the camera move and the world's motion (rain, steam, flame, dancers, aircraft) well and gets the single acting beat wrong about half the time; prompts now state what each hand and the eye line do from the first frame to the last, and use only moves the still can make.
