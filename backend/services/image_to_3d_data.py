"""Image-to-3D (TRELLIS.2) preset, declared as data.

Every number below is the value the measured run used, not a guess: one
picture per run on a 16 GB RTX 40-series card, ComfyUI 0.39 built-in nodes,
settings from ComfyUI's own "Pixal3D & TRELLIS.2: Image to Model" template
(TRELLIS.2 branch), on 2026-10-17. Three full-figure stills rendered in
121-139 s at 9.3-9.4 GB peak in ComfyUI; side views clean, the back invented
but coherent, faces approximate (about an 80 px face in the input). Change a
value only after rendering with the new one and judging it next to these.

Only the seed is a person's choice in v1. Fewer steps, a lower upsample or a
smaller texture were not rendered, so they are not offered.
"""

from __future__ import annotations

REGISTRY_ID = "trellis2-int8"

# Loader file names, as the registry installs them.
FILES = {
    "unet": "trellis_2_int8_convrot.safetensors",
    "image_encoder": "dino_v3_vit_l.safetensors",
    "shape_vae": "trellis_2_shape_vae_bf16.safetensors",
    "texture_vae": "trellis_2_texture_vae_bf16.safetensors",
    "cutout": "birefnet.safetensors",
}

PRESET = {
    # Cut-out square the conditioning sees; the template's size.
    "crop": 1024,
    # Sparse structure: 12 steps, cfg 7.5 with the late-cfg override at 0.667,
    # rescale 0.7, shift 5.0, decoded to a 32^3 occupancy grid.
    "structure": {"steps": 12, "cfg": 7.5, "cfg_override_start": 0.667, "rescale": 0.7,
                  "shift": 5.0, "sampler": "euler", "scheduler": "normal", "resolution": "32"},
    # Shape at 512: 20 steps, cfg 7.5, override from 0.769, rescale 0.5.
    "shape": {"steps": 20, "cfg": 7.5, "cfg_override_start": 0.769, "rescale": 0.5,
              "sampler": "euler", "scheduler": "normal"},
    # Upsampled shape: 12 steps at 1536. This stage is the run's peak
    # (53.6 s, 9,346 MiB of the 138.6 s run).
    "shape_hr": {"steps": 12, "cfg": 7.5, "sampler": "euler", "scheduler": "simple",
                 "resolution": 1536},
    # Texture latent: 12 steps at cfg 1.0 (29.5 s, 7,490 MiB).
    "texture": {"steps": 12, "cfg": 1.0, "sampler": "euler", "scheduler": "normal"},
    # Mesh clean-up: remesh at 768 (udf), 20 smoothing passes, drop pieces under
    # 1 %, decimate to 700k faces. Gave a ~698k-triangle, 39 MB textured GLB.
    "remesh": {"resolution": 768, "sign_mode": "udf", "smooth_iters": 20,
               "drop_small_components": 0.01},
    "target_faces": 700_000,
    # UV unwrap and bake at 4096 px (unwrap 7.9 s, bake 6.9 s).
    "texture_size": 4096,
    # Attention backend. Comfy kitchen attention ran 12 % faster on one of the
    # three test images at the same VRAM; pytorch is the one measured on all three.
    "attention": "pytorch attention",
}

# Preview renders saved next to the model: the textured front and a clay
# (solid) front, orbit camera at distance 2.0, 35 degree lens.
PREVIEW = {"size": 1024, "distance": 2.0, "fov": 35.0, "background": "#3c3c3c"}

# What the delivered GLB is, for the sidecar and for any scene that places it.
# Read from the 2026-10-17 outputs: Y up, front facing +Z, one mesh normalised
# to height 1.0 and centred on the origin, feet at y = -0.5.
GLB_FRAME = {
    "up_axis": "+Y",
    "front_axis": "+Z",
    "units": "normalised, height 1.0, centred on origin",
    "ground_offset_y": 0.5,
}

# Measured run, for the page's time line and the GPU booking.
MEASURED = {"seconds": (121, 139), "comfyui_peak_mib": (9346, 9448),
            "card": "16 GB", "comfyui": "0.39"}

# Every node class the graph uses; checked against the running ComfyUI first.
NODE_CLASSES = (
    "LoadImage", "LoadBackgroundRemovalModel", "RemoveBackground", "ImageCropToMask",
    "SaveImage", "UNETLoader", "ModelAttentionBackend", "CLIPVisionLoader", "VAELoader",
    "Trellis2Conditioning", "CFGOverride", "RescaleCFG", "ModelSamplingSD3",
    "EmptyTrellis2LatentStructure", "KSampler", "VaeDecodeStructureTrellis2",
    "Trellis2ShapeStage", "Trellis2UpsampleStage", "Trellis2TextureStage",
    "VaeDecodeShapeTrellis", "VaeDecodeTextureTrellis", "GetMeshInfo", "RemeshMesh",
    "DecimateMesh", "MeshSmoothNormals", "PaintMesh", "SaveGLB", "UnwrapMesh",
    "BakeTextureFromVoxel", "ApplyTextureToMesh", "CreateCameraInfo", "RenderMesh",
)

# Footer stage text, in run order, keyed by the node that starts the stage.
STAGES = (
    ("bg_mask", "cut-out"),
    ("ks_struct", "shape"),
    ("ks_shape_hr", "detail"),
    ("ks_tex", "texture"),
    ("unwrap", "bake"),
    ("save_tex", "save"),
)


def seeds_from(seed: int) -> tuple[int, int, int]:
    """Structure, shape and texture seeds from one seed (the test used three
    different seeds; one seed a person can repeat gives the same model)."""
    base = int(seed) % (2 ** 32)
    return base, (base + 1) % (2 ** 32), (base + 2) % (2 ** 32)
