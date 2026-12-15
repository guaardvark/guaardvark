"""Wan image-to-video conditioned on pictures at any frames of the clip.

ComfyUI's WanFirstLastFrameToVideo pins a run of frames at the start of a
clip and a run at the end. This node pins pictures anywhere: a keyframe every
80 frames of a 481-frame take, the last frames of the previous clip at the
start of the next one, or both. It builds the same conditioning the stock
node does (the pinned frames over a grey video, VAE-encoded as
``concat_latent_image``, and a ``concat_mask`` that is 0 where a frame is
given), so the Wan 2.2 image-to-video experts read it the way they read a
first and last frame.

``frames`` is JSON: a list of {"image": <file in ComfyUI's input folder>,
"frame": <pixel frame index>}; a negative index counts from the end. Each
picture is scaled to the clip's size, centre-cropped, as the stock node does.

A row may carry "strength" (0 to 1, 1 when absent). 1 pins the picture as the
stock node pins a frame, mask 0. A lower strength writes the mask as
1 - strength, which tells the model the frame is only partly given, so it
may depart from the picture; 0 leaves the row out. The stock nodes only ever
write 0 and 1 here, and whether the Wan experts were trained on anything
between was not established, so what such a value does is found by rendering.
``soft_pins`` off pins every row at full strength.

Mask layout, as in the stock node: the Wan VAE turns frame 0 into the first
latent and every following run of four frames into one latent, and the mask
keeps four slots per latent, so pixel frame f > 0 is slot f + 3 and frame 0
fills the first latent's four slots.
"""
from __future__ import annotations

import json

import numpy as np
import torch
from PIL import Image, ImageOps

import comfy.model_management
import comfy.utils
import folder_paths
import node_helpers


# Longer than one Wan clip: sampled in context windows, encoded in tiles.
LONG_TAKE_FRAMES = 81


def _load(name: str) -> torch.Tensor:
    path = folder_paths.get_annotated_filepath(name)
    img = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    arr = np.asarray(img).astype(np.float32) / 255.0
    return torch.from_numpy(arr)[None]


def parse_frames(spec: str, length: int) -> list[tuple[str, int]]:
    """[(image, frame)] sorted by frame; raises on a frame outside the clip."""
    rows = json.loads(spec or "[]")
    if not isinstance(rows, list):
        raise ValueError("frames must be a JSON list")
    out = []
    for row in rows:
        frame = int(row["frame"])
        if frame < 0:
            frame += length
        if not 0 <= frame < length:
            raise ValueError(f"frame {row['frame']} is outside the {length}-frame clip")
        out.append((str(row["image"]), frame))
    frames = [f for _, f in out]
    if len(set(frames)) != len(frames):
        raise ValueError("two pictures are pinned to the same frame")
    return sorted(out, key=lambda r: r[1])


def parse_pins(spec: str, length: int) -> list[tuple[str, int, float]]:
    """[(image, frame, strength)] sorted by frame; raises on a strength outside 0 to 1."""
    strengths = {}
    for row in json.loads(spec or "[]"):
        frame = int(row["frame"])
        strength = float(row.get("strength", 1.0))
        if not 0.0 <= strength <= 1.0:
            raise ValueError(f"strength {row.get('strength')} at frame {row['frame']} is outside 0 to 1")
        strengths[frame + length if frame < 0 else frame] = strength
    return [(name, frame, strengths[frame]) for name, frame in parse_frames(spec, length)]


def mask_slots(frame: int) -> slice:
    return slice(0, 4) if frame == 0 else slice(frame + 3, frame + 4)


class GuaardvarkWanKeyframesToVideo:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "positive": ("CONDITIONING",),
                "negative": ("CONDITIONING",),
                "vae": ("VAE",),
                "width": ("INT", {"default": 832, "min": 16, "max": 16384, "step": 16}),
                "height": ("INT", {"default": 480, "min": 16, "max": 16384, "step": 16}),
                "length": ("INT", {"default": 81, "min": 1, "max": 16384, "step": 4}),
                "batch_size": ("INT", {"default": 1, "min": 1, "max": 4096}),
                "frames": ("STRING", {"multiline": True, "default": "[]"}),
            },
            "optional": {
                "soft_pins": ("BOOLEAN", {"default": True}),
            },
        }

    RETURN_TYPES = ("CONDITIONING", "CONDITIONING", "LATENT")
    RETURN_NAMES = ("positive", "negative", "latent")
    FUNCTION = "execute"
    CATEGORY = "conditioning/video_models"

    def execute(self, positive, negative, vae, width, height, length, batch_size, frames, soft_pins=True):
        pinned = [(name, frame, strength if soft_pins else 1.0)
                  for name, frame, strength in parse_pins(frames, length)]
        pinned = [row for row in pinned if row[2] > 0.0]
        if not pinned:
            raise ValueError("pin at least one picture")
        scale = vae.spacial_compression_encode()
        latent_t = ((length - 1) // 4) + 1
        latent = torch.zeros([batch_size, vae.latent_channels, latent_t, height // scale, width // scale],
                             device=comfy.model_management.intermediate_device())
        image = torch.ones((length, height, width, 3)) * 0.5
        mask = torch.ones((1, 1, latent_t * 4, latent.shape[-2], latent.shape[-1]))
        for name, frame, strength in pinned:
            pic = comfy.utils.common_upscale(_load(name).movedim(-1, 1), width, height, "bilinear", "center").movedim(1, -1)
            image[frame] = pic[0]
            mask[:, :, mask_slots(frame)] = 1.0 - strength
        if length > LONG_TAKE_FRAMES:
            # A whole take at once: the plain encode runs out of memory at HD,
            # and its fallback left the card too full to load the experts
            # (481 frames at 1280x736 on 16 GB, 2026-12-04). Spatial tiles
            # only, so the causal VAE still reads the take as one sequence.
            concat_latent_image = vae.encode_tiled(image[:, :, :, :3], tile_x=512, tile_y=512, overlap=64)
            comfy.model_management.soft_empty_cache()
        else:
            concat_latent_image = vae.encode(image[:, :, :, :3])
        mask = mask.view(1, mask.shape[2] // 4, 4, mask.shape[3], mask.shape[4]).transpose(1, 2)
        values = {"concat_latent_image": concat_latent_image, "concat_mask": mask}
        positive = node_helpers.conditioning_set_values(positive, values)
        negative = node_helpers.conditioning_set_values(negative, values)
        return (positive, negative, {"samples": latent})


NODE_CLASS_MAPPINGS = {"GuaardvarkWanKeyframesToVideo": GuaardvarkWanKeyframesToVideo}
NODE_DISPLAY_NAME_MAPPINGS = {"GuaardvarkWanKeyframesToVideo": "Wan Keyframes To Video (Guaardvark)"}
