# Long takes: why a join shows, and what each setting does about it

A single-pass long take passes through a pinned keyframe every 40 frames (`backend/services/long_shot.py`). This file lists the ways such a join can show, how likely each is to be what a viewer sees, how to find it in a frame sequence, and which setting works on it. The sources behind the reasoning are in [RESEARCH.md](RESEARCH.md).

The ranking is reasoning from the code, from the measurements recorded in its comments and from how other projects handle the same problem. The settings are off by default. The lab script (`scripts/long_take_join_lab.py`) renders one take through each of them so the ranking can be checked by eye; see "Trying them" below. What the first lab run showed, and which settings it removed, is under "First renders".

## What the code pins, exactly

Checked with `long_take_seams.pin_layout` and the keyframe node's tests:

- The Wan VAE packs frame 0 into the first latent step and every following four frames into one step. Pins land on frames 0, 40, 80, ...: each is the **last frame of its step**, the place a single end frame has in a first/last frame clip. The other three frames of that step are gray. No pin is off a step boundary.
- The context window is 81 frames with 44 overlap: 21 steps, a new window every 10 steps, which is 40 frames, the pin spacing. So **every pin is the first step of one window, the last step of another, or both**, and the middle of a third. With the pyramid fuse the window a pin opens contributes about 8% at that step and the window it is in the middle of about 85 to 92%.
- A pin is hard: mask 0 at one frame. The model is told that frame is given and reproduces the still there.
- After the render: RIFE doubles the frame rate in the graph, then the tone correction runs, then (zooms only) the retime, then the measurement.

## Mechanisms, most likely first

### 1. The keyframe's own sharpness and grain arrive in one frame (likely)

A keyframe is a still from an image model, made at 1280x736 and scaled to the video's size. The frames around it are video-model frames: softer, with the model's own grain. A hard pin makes the take reproduce the still at that frame, so detail steps up at the pin and falls away after it. The recorded brightness snap (56, 63, 68 at a pin before tone correction) shows the pinned frame does take on the still's look; tone correction removes the brightness and color part and nothing removes the detail part. Halfway keyframes add to it: they lay a shrunk, sharper picture over an enlarged, softer one.

- On screen: a brief sharpening, a "pop", every 2.5 seconds; on a slow move it reads as the picture snapping into focus.
- In the frames: fine detail at the pin's frame above the frames around it (`detail_fine_ratio` above 1; `detail` flag).
- Settings: `pin_strength_low` (the detail pass is pinned softly or not at all), `pin_soften`, `pin_grain` (the still is brought toward a video frame before pinning), `detail_sigma` (detail evened out after the render).

### 2. The model repaints toward the pin (likely)

Between pins the model invents detail of its own; at the pin the still's detail is required. Over the frames before a pin the picture changes in ways the camera move does not explain, and the two versions can overlap for a few frames as a double exposure. The module's comments already describe the extreme of it: with pins 80 frames apart the model would "hold the camera and repaint".

- On screen: texture that swims or cross-fades just before a keyframe; fine structures (branches, faces) change shape without moving.
- In the frames: change left over once motion is taken out (`residual_ratio`), and a drop in mid detail beside it (`ghost`).
- Settings: `pin_strength` (the take may settle near the keyframe and not on it), `pin_strength_low`.

### 3. The camera hitches at the pin (likely for pans and cranes, less for zooms)

One still gives the model a position and no velocity. Measured in this repository: chained clips slowed from 0.6 to 0.2 %/frame after every keyframe; a single pass with pins 80 frames apart surged and stalled (0.41 to 1.18 %/frame); at 40 frames it held 0.38 to 0.62 %/frame, still a factor of 1.6. The retime evens a zoom afterwards. A pan or crane is not retimed.

- On screen: the move breathes, easing into each keyframe and out of it.
- In the frames: flow speed at the join against the speed around it (`speed_ratio`), speed after against before (`speed_change`), a turn of the camera motion (`direction_change_deg`).
- Settings: `pin_strength`.

### 4. Every pin sits on a window edge (possible; effect unknown)

A window that starts at a pin reads, as its opening frame, a latent step that holds three gray frames and the picture, with a mask that says three quarters of it is unknown. That window counts for little at the pin itself but its reading of its own start shapes the steps after it, where its weight grows. Whether this shows is not known; it costs one render to find out.

- In the frames: any of the above, at pins only when the window stride equals the pin spacing.
- Settings: `window: {"overlap": 40}` moves window starts to steps 11, 22, ... so only window ends meet pins; `window: {"fuse": "overlap-linear"}` gives a window full weight outside its overlap.

### 5. Softness the finishing passes add (possible, small)

The retime makes in-between frames by blending two warped neighbors, which softens them, while a pin's frame maps to itself and stays crisp. RIFE's in-between frames are softer than the frames it was given. Both add a little to mechanism 1.

- In the frames: the same `detail_fine_ratio`, present in the finished take but not in the raw one. The lab writes both.
- Settings: `detail_sigma` runs after the retime.

### 6. Brightness and color step (known, already handled)

Measured and corrected by `tone_sigma` (default 16). The correction is one value per frame, so a change of tone in part of the frame is not corrected.

- In the frames: `brightness_step` in the existing seam rows.

### 7. Pins off latent-step boundaries (ruled out for long takes)

The bridge measured 4.48x against 1.68x when a pinned run started off a step boundary. Long take pins are always the last frame of a step, including the halfway pins. Lead frames, when on, fill the step from its first frame.

## The settings

All are on a take's `settings`, checked by `long_shot.JOIN_SETTINGS`, off at the values below except `pin_strength`, which a new take starts at 0.7 (see "Second renders"), and changeable through `PATCH /api/long-shot/<id>/plan` or the "Joins (experimental)" section of the Long Take page.

| Setting | Off | What it does | Works on |
|---|---|---|---|
| `pin_strength` | 1.0 | Mask of the keyframes between the first and the last becomes 1 - strength | 2, 3 |
| `pin_strength_low` | none | The low-noise expert gets its own pin strength (0: not shown those keyframes) | 1, 2 |
| `pin_soften` | 0 | Blur each keyframe (sigma, px at video size) before pinning | 1 |
| `pin_grain` | 0 | Add noise (gray levels) to each keyframe before pinning | 1 |
| `window` | none | Override the context window's overlap, fuse, length, schedule | 4 |
| `detail_sigma` | 0 | After the render: hold fine and mid detail to their course over this many frames | 1, 5 |
| `seam_report` | basic | "extended" stores the full join measurement with the take | measuring |

What is known about each: the graph and mask each produces is tested; the after-render pass and the measurement are tested on synthetic clips; one rendered take per setting is described under "First renders". Strengths between 0 and 1 are values the stock nodes never write; at 0.7 the take still landed on its keyframes.

A setting that renders worse than the baseline should be removed, not kept as an option (AGENT_GUIDE.md, section 12).

## Measuring

`backend/services/long_take_seams.py` measures any mp4:

    python -m backend.services.long_take_seams take.mp4 --seams 80,160,240 --sheet joins.png

Per join it gives the ratios named above, a `flags` list, and `stands_out`: how many typical deviations each measure sits above the take's frames away from its joins. A join with nothing standing out is one the measure cannot tell from the rest of the take. The levels were set on synthetic clips; a render may show that a viewer sees less, or more, than they flag.

## Trying them

    backend/venv/bin/python scripts/long_take_join_lab.py

renders one 10 second take at the quick size through each setting and a few combinations, same keyframes and seed, after naming the GPU time and waiting for "yes". It writes every variant, contact sheets of the frames around each join, the measurements, and an `index.html` that shows them together.

A suggested order, and what in the sheets decides each:

1. `baseline` against `baseline_again`: if these two differ at the joins as much as any variant differs from the baseline, the comparison cannot tell variants apart and the seed is not holding; stop and find out why.
2. `detail_free` and `detail_soft`: in the full-size half of each cell, the outlined frame should be no crisper than its neighbors. If it is, and the take still arrives on each keyframe's composition, mechanism 1 is the main one and this is the fix. If the composition drifts off the keyframes (the scaled-down halves no longer match the keyframe pictures), the detail pass needs its pins.
3. `prep_soften`: the same check with hard pins. If it helps as much as step 2, prefer it: the mask stays at the 0 and 1 the stock nodes write.
4. `combo_soft_window`: the two settings that measured best on the first run, together.
5. `window_overlap40` and `window_linear`: if either removes a beat the baseline has at every pin, mechanism 4 is real.
6. `pin_soft`: if the joins soften but the take no longer lands on its keyframes, the strength is too low to keep.
7. `post_detail` (CPU, made from the baseline): the fallback when no render-time setting is enough.

## First renders

One push-in take (10 s, 640x352, Wan 2.2 14B I2V with Lightning, seed 1234, keyframes every 40 frames) rendered through every setting then offered, 2026-12-15. The numbers are the mean `stands_out` at the three joins (lower is better); two identical baseline renders differed by about 0.5 to 1.

| Variant | Fine detail | Camera | Reading of the frames |
|---|---|---|---|
| baseline, baseline_again | 2.4, 2.1 | 2.2, 1.4 | No join flagged or findable; none seen |
| pin_soft (0.7) | 0.4 | 0.7 | Lowest; still lands on the keyframes |
| window_overlap40 | 1.4 | 0.8 | Slightly lower |
| post_detail (8) | 0.7 | 2.0 | Slightly lower |
| prep_codec (`pin_crf` 30) | 9.7 | 5.9 | The pinned frame is visibly blurred |
| lead3 (`pin_lead_frames` 3) | 2.2 | 7.4 | Camera beat at the joins, and the whole take turns darker and more contrasty |
| post_repair (`join_repair_frames` 2) | 7.8 | | Detail flagged at the joins |

The joins of a zoom were already hard to find before any setting, so this run says more about which settings do harm than about which help. `pin_crf`, `pin_lead_frames` and `join_repair_frames` rendered worse than the baseline and were removed. Moves whose keyframes are rendered independently ("other", "static") pin 80 frames apart and are where the remaining settings still need a render.

## Second renders

A take whose keyframes are drawn separately, where a join has the most to hide: an "other" move along a lantern-lit market street (10 s, 640x352, Wan 2.2 14B I2V with Lightning, seed 1234, three keyframes each rendered from its own description, one join at frame 160), 2026-12-16. `speed` is the camera's change of speed at the join against the motion around it; both identical baseline renders read 1.29.

| Variant | Fine detail | Speed | Reading of the frames |
|---|---|---|---|
| baseline, baseline_again | 0.96, 1.02 | 1.29, 1.29 | No join visible in the stills around frame 160 |
| pin_soft (0.7) | 1.05 | 0.80 | As baseline in the stills; lower speed change |
| detail_free (`pin_strength_low` 0) | 0.95 | 0.62 | The join is no longer found, but the whole picture departs from the keyframe (sharper background, other people): it no longer lands on it |
| detail_soft (0.8 / 0.2) | 0.96 | 0.76 | As baseline in the stills |
| prep_soften (0.6 px) | 0.92 | 0.73 | As baseline in the stills |
| window_overlap40 | 1.05 | 0.83 | As baseline in the stills |
| window_linear | 0.97 | 1.35 | Higher speed change than baseline |
| combo_soft_window | 0.92 | 0.85 | As baseline in the stills |
| post_detail (8, CPU) | 0.98 | 1.29 | No change to the camera |

Both runs agree that softer pins (`pin_soft`, `detail_soft`, `prep_soften`) lower the measured change at a join and that `window_linear` does not help. Neither run shows a join a viewer would see in the stills; the remaining question is whether the speed change is visible when the take plays, which a viewer has to judge at full size. One join, one seed and the quick size each time.

Since 2026-12-16 a new take starts with `pin_strength` 0.7, the one setting that measured lowest on the zoom and lower than the baseline on the drawn take while still landing on the keyframes in both. The rest stay off. A quick turn's hold pins stay at full strength so the turn still lands at its time. `scripts/long_take_join_lab.py` still compares against exact pins (`pin_strength` 1.0).
