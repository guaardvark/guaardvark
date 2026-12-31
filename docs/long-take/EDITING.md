# Directing and reviewing a Long Take

## Before rendering

Open **Camera preview** in the player. Scrub or play the keyframes to check framing. The preview moves still pictures in the browser. It cannot predict generated actors, occlusion, or camera motion. Large changes in luminance or composition between adjacent thumbnails raise review hints. These checks do not identify people.

Click or drag on a zoom to place its anchor. Saving an anchor or changing a movement can mark dependent pictures for regeneration. Set the Motion text to match the camera path. The single-pass model still reads that text for the whole shot.

- Change stretch lengths in four-frame increments between half and one normal stretch. The total must remain at least four seconds. A quick turn must fit within its stretch.
- Forward-built pans, cranes and pull-backs can change direction between generated pictures. Push-ins build backwards from the destination. Mixing the two construction orders would create circular picture dependencies.
- Easing changes the position of an intermediate picture. The model can depart from this path. The existing constant-speed zoom retimer would erase timing changes and is skipped on custom paths.
- Save presets locally in this browser. They appear on plans with the same base move, stretch count and frame limit.

**Copy or continue** creates a separate project without starting a job. A range copies the selected keyframes and their settings. Render it separately to check the stretch, allowing for changes from reduced context. A continuation uses the last actual video frame as its opening picture. Plan and review it separately. It does not transfer camera velocity, join the videos, or guarantee identity continuity.

## Keep the same character

A take has a character when it opens on a picture you supplied or when you choose a Cast member. When MOSS-Image Edit is installed, its later pictures are then edited pictures (**Edit from the one before**, under Take settings; without the editor they are drawn from words), so the person, the clothes and the framing carry over while the place changes. New places are made from the opening picture itself, or from the last picture you supplied, because editing an edit wears the character away; after a change of pose or of what they hold, the next picture goes on from that one. Moves that build their own pictures (pull back, pan, crane, track) keep doing so. A push-in needs a closing picture to build from, so a take planned from an opening picture alone is given another move.

- **Pick the character once.** A Cast member's LoRA is used on the model it was trained for: it draws the pictures made from words, loads on the picture editor when it was trained for MOSS-Image, and, when it was trained for Z-Image, repaints a face that an edit changed. A character LoRA chosen under Picture LoRAs repaints the face too, when it is the only Z-Image LoRA on the take.
- **Who is in this take** (Take settings) is written from the first picture and starts the prompt of every clip that does not sing. Correct it there; the clips are then made again.
- **Keep the face the same** compares faces with the first picture, and with the photos of a Cast member. A picture that lost the face is repainted with the character's LoRA or edited once more; a clip that lost it is rendered once more on another seed, unless one of its own pictures already shows someone else. The last clip has no next picture to land on, so its second try ends on the picture it opened with. The better try is kept, the other stays as an earlier version, and a face mark shows where it still differs. A small or turned-away face is not judged, and nothing is compared when the first picture's own face is that small or turned; Take settings then says so.
- Changes of **place** keep a face; changes of **pose** draw it again, and the editor often replaces the background and the light as well. Let the clip's note carry the action, and say the time of day in every change of place.

## Follow a character

Choose **Follow a moving character** and **Edit from the one before**. Follow uses MOSS-Image Edit to build each edited picture from its immediate predecessor. A supplied picture starts a new reference for the edits after it. With automatic selection, a new Follow plan uses separate drawings if the editor is unavailable.

Use **Character to follow** for lasting details, such as a white duck with an orange beak and red knitted scarf. Saving this description marks edited pictures for regeneration and preserves the supplied pictures. The description guides the editor and cannot guarantee identical appearance.

Review each timed change before making pictures. Click its type to edit it. Use **Place** for a new background with the character held in position. Use **Pose** to let the character step, sit or jump while keeping the setting. If a shot needs both a new room and a jump, give each change its own keyframe. After inserting or reordering pictures, review hand-written changes again. The builder rewrites automatic changes whose reference has changed.

## After rendering

Enable detail and motion measurements before rendering for the extended report. In **Review & history**, select a flag to loop the surrounding second on either side. A quick turn can explain a flagged change. Compare the finished take against the raw output or an older render at the same elapsed time. Comparisons are approximate, especially when versions have different durations.

Undo and redo keep up to 30 edits per take. Completed versions persist separately until deleted. Restoring a version restores the plan, keyframe references, settings, seed, video and measurements. Old projects acquire a version of the current render on the next edit or stage. The original settings of already stale legacy videos cannot be reconstructed. Deleting a version removes unshared raw and finished videos. Intermediate files and undo pictures can remain until the take is deleted.

For the current render, copy the video into the local editor bin or start a Film Crew script or Audio Foundry effects prompt from the scene description. These handoffs never approve a storyboard or start audio generation.

## Evaluation limits

An offline flow scan of three existing 10-second, 640×352 takes used 160-pixel analysis width. Horizontal motion was negative in 100% of the right pan's transitions, 99% of the right track's transitions, and 72% of the follow's transitions. The pan's three measured join speed ratios were 1.069, 1.099 and 1.269. A dominant translation is plausible for this pan. Whole-frame flow alone cannot show whether a subject stays in place or retains its identity. There was no crane example in that set.

Keep automatic pan and crane retiming off until matched renders demonstrate improvement. Test the same pictures and seed across quick, draft and full sizes. Compare speed variation at joins, edge warping and subject distortion during playback. For tracking, check subject position, clothing and face consistency separately. For continuations, check the last and first seconds together. The existing [join lab](../../scripts/long_take_join_lab.py) and [diagnosis](DIAGNOSIS.md) describe the measurement workflow.
