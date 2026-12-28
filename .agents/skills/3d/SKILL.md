---
name: 3d
description: >-
  Turn one picture into a textured 3D model (.glb) on the user's own GPU through Guaardvark
  (TRELLIS.2): a prop, a product, a full-figure character or a Cast Library sample. Use when the
  user asks to make a 3D model, a GLB, a mesh or "a model I can turn around" from an image.
---

# 3D models with Guaardvark

Read `setup` first if the backend or the `comfyui` plugin state is unknown.

## Before spending the GPU

1. `GET /api/image-to-3d/capabilities`. `available: true` means the TRELLIS.2 pack is installed
   and ComfyUI is up. Otherwise `reason` says what is missing: relay it. The pack installs from
   Manage Image Models → 3D models (about 9 GB). Do not start an Install unless the user asked.
2. `inspect_gpu`. A model books about 9.5 GB of GPU memory for about 2-2.5 minutes on a 16 GB
   card and unloads the chat model while it runs. Say so before starting, and wait for a render
   already holding the GPU rather than stacking another.

## Make one: MCP `generate_3d_model`

- `image`: a path or served URL of the picture. In Guaardvark's chat the attached picture is
  used when `image` is omitted.
- Or `cast_subject_id` + `cast_sample_id`: an approved Cast Library sample, resolved on the
  server (an unapproved one is refused). For characters pick a full-body front sample.
- `seed`: repeat a result exactly; omit for a new take.
- Pictures that work: one subject, plain or simple background, even light, the whole subject in
  frame. The back of the model is invented; faces come out approximate.
- Over MCP the call returns `3D model queued as job tooljob_...` at once. Poll
  `get_generation_status(batch_id="tooljob_...")` every 15-30 s until `done` (it returns the
  GLB URL) or `failed` (it returns the reason). `wait_for_result: true` waits up to 60 s, which
  is shorter than a model takes, so polling is the normal path.

## What comes back

- `Model (.glb)`: `/api/outputs/generated_3d/<stem>.glb`, glTF 2.0 binary, one mesh of about
  700k triangles with a 4096 px base-colour and metallic-roughness texture (about 39 MB).
- `Vertex-colour model`: `<stem>_vc.glb`, no UVs (about 21 MB).
- `Preview`: a lit front render, shown inline in chat.
- Frame: Y up, front facing +Z, height normalised to 1.0, centred on the origin with the feet
  at y = -0.5. To stand it on a floor at y = 0, add 0.5 on Y and scale by the real height in metres.
- Moves for a standing person or robot: `POST /api/image-to-3d/models/<stem>/moves` starts a tool
  job (under a minute); poll it like the model's own job. The record then has `urls.glb_moves` (the
  model with a 52-bone skeleton and every animation), `urls.glb_vertexcolor_moves` (the same, lighter) and `moves` (their names and lengths). A 409
  `MODEL_NOT_INSTALLED` names the pack to install under `details.install`. A model that is not a
  figure, or whose arm is joined to its body, fails with the reason: relay it.
- `GET /api/image-to-3d/models` lists past results with counts, bounds and seed
  (`?subject_id=` for one Cast member). Studio → 3D shows them in an orbit viewer.
