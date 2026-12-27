"""The weights the upscaling plugin installs, as plain data.

Standard library only: the backend reads this file by path to list the models
while the plugin is stopped (backend/services/model_library.py).
"""
from typing import Any, Dict, List

# size_bytes: the file's published size (Content-Length of its url, read
# 2026-11-23), compared against the copy on disk.
# vram_mb: the most the upscaling service holds on the GPU while it runs a job
# with the model (CUDA context included), which the backend books before it
# submits one; vram_measured says what the figure came from. A model with no
# figure is booked at UNMEASURED_VRAM_MB.
# precisions: the only precisions the model may be loaded at, for one that is
# wrong at some of them. A model without the field runs at whatever spandrel
# says its architecture supports (allowed_precisions).
# license: the license of the weights and whether it allows commercial use
# ("yes", "no", "conditional" or "unknown"), read 2026-12-02 from the
# author's repository and, for the community ESRGAN models, their OpenModelDB
# entries. The backend reads it from the model list; with its Commercial-safe
# models setting on it installs and runs only the "yes" ones.
_BSD_3 = {
    "name": "BSD 3-Clause License", "spdx": "BSD-3-Clause",
    "url": "https://github.com/xinntao/Real-ESRGAN/blob/master/LICENSE", "commercial": "yes",
}
_CC_BY_NC_SA_4 = {
    "name": "Creative Commons Attribution-NonCommercial-ShareAlike 4.0", "spdx": "CC-BY-NC-SA-4.0",
    "url": "https://creativecommons.org/licenses/by-nc-sa/4.0/", "commercial": "no",
}
_MIT_FACEXLIB = {
    "name": "MIT License", "spdx": "MIT",
    "url": "https://github.com/xinntao/facexlib/blob/master/LICENSE", "commercial": "yes",
}
MODEL_REGISTRY: List[Dict[str, Any]] = [
    {
        "name": "HAT-L_SRx4",
        "license": {
            "name": "Apache License 2.0", "spdx": "Apache-2.0",
            "url": "https://github.com/XPixelGroup/HAT/blob/main/LICENSE", "commercial": "yes",
        },
        "scale": 4,
        "size_mb": 159,
        "size_bytes": 165774123,
        # fp16 returns NaN for every pixel, which saves as a black picture.
        # One 1280x720 frame at tile 400 on a 16 GB consumer GPU, 2026-11-25:
        # fp16 all NaN; bf16 clean in 10.4 s; fp32 clean in 19.5 s.
        "precisions": ("bf16", "fp32"),
        "url": "https://huggingface.co/jaideepsingh/upscale_models/resolve/main/HAT/HAT-L_SRx4_ImageNet-pretrain.pth",
    },
    {
        "name": "RealESRGAN_x4plus",
        "license": _BSD_3,
        "scale": 4,
        "size_mb": 64,
        "size_bytes": 67040989,
        "vram_mb": 2200,
        "vram_measured": "not measured (not installed where measured); RRDBNet with 23 blocks like 4x-UltraSharp, so its figure",
        "url": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth",
    },
    {
        "name": "RealESRGAN_x2plus",
        "license": _BSD_3,
        "scale": 2,
        "size_mb": 64,
        "size_bytes": 67061725,
        "vram_mb": 2200,
        "vram_measured": "not measured (not installed where measured); the x4plus RRDBNet on a pixel-unshuffled input, so at most 4x-UltraSharp's figure",
        "url": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.1/RealESRGAN_x2plus.pth",
    },
    {
        "name": "RealESRGAN_x4plus_anime_6B",
        "license": _BSD_3,
        "scale": 4,
        "size_mb": 17,
        "size_bytes": 17938799,
        "vram_mb": 2200,
        "vram_measured": "not measured (not installed where measured); RRDBNet with 6 blocks, an upper bound from 4x-UltraSharp",
        "url": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.2.4/RealESRGAN_x4plus_anime_6B.pth",
    },
    {
        "name": "realesr-animevideov3",
        "license": _BSD_3,
        "scale": 4,
        "size_mb": 6,
        "size_bytes": 2504012,
        "vram_mb": 800,
        "vram_measured": "not measured (not installed where measured); RealESRGAN Compact like realesr-general-x4v3 with fewer layers, so at most its figure",
        "url": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-animevideov3.pth",
    },
    {
        "name": "realesr-general-x4v3",
        "license": _BSD_3,
        "scale": 4,
        "size_mb": 6,
        "size_bytes": 4885111,
        "vram_mb": 800,
        "vram_measured": "752 MiB held after one 1024x1024 still (service total, CUDA context included; the job ended between samples); fp16, tile 400, a 16 GB consumer GPU, 2026-10-12",
        "url": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-x4v3.pth",
    },
    {
        "name": "4x-UltraSharp",
        "license": _CC_BY_NC_SA_4,
        "scale": 4,
        "size_mb": 67,
        "size_bytes": 66961958,
        "vram_mb": 2200,
        "vram_measured": "2142 MiB peak (service total, CUDA context included) over ten 1280x720 frames and 2140 on one 1024x1024 still; fp16, tile 400, a 16 GB consumer GPU, 2026-10-12",
        "url": "https://huggingface.co/Kim2091/UltraSharp/resolve/main/4x-UltraSharp.pth",
    },
    {
        "name": "4x_NMKD-Superscale-SP_178000_G",
        "license": {"name": "WTFPL", "spdx": "WTFPL", "url": "http://www.wtfpl.net/", "commercial": "yes"},
        "scale": 4,
        "size_mb": 67,
        "size_bytes": 66958607,
        "vram_mb": 2200,
        "vram_measured": "not measured; ESRGAN with the same 16,697,987 parameters as 4x-UltraSharp (checked with spandrel), so the same figure",
        "url": "https://huggingface.co/gemasai/4x_NMKD-Superscale-SP_178000_G/resolve/main/4x_NMKD-Superscale-SP_178000_G.pth",
    },
    {
        # The default (plugin.json default_model), chosen as the default 2026-11-28
        # against one 5 s 1280x720 clip taken to 4K on a 16 GB consumer GPU:
        # HAT-L took about 29 min (0.094 fps) and is black at fp16 (2026-11-25);
        # realesr-general-x4v3 smoothed bark and cloth to a waxy look.
        "name": "4x_foolhardy_Remacri",
        # OpenModelDB lists it as CC BY-NC-SA 4.0; the Hugging Face copy this
        # url serves declares no license.
        "license": _CC_BY_NC_SA_4,
        "scale": 4,
        "size_mb": 67,
        "size_bytes": 67025055,
        "vram_mb": 2200,
        "vram_measured": "not measured; ESRGAN with the same 16,697,987 parameters as 4x-UltraSharp (checked with spandrel), so the same figure",
        "url": "https://huggingface.co/FacehugmanIII/4x_foolhardy_Remacri/resolve/main/4x_foolhardy_Remacri.pth",
    },
]


# size_bytes: the file's published size (Content-Length of its url, read
# 2026-11-23). GFPGANv1.4.pth carries none: its size_mb is approximate and was
# not checked against a download.
FACE_ENHANCE_MODEL = "GFPGANv1.4"
GFPGAN_FILE = "GFPGANv1.4.pth"
FACE_ENHANCE_FILES: List[Dict[str, Any]] = [
    {
        "file": GFPGAN_FILE,
        "size_mb": 332,
        # The repository is Apache 2.0 "except for the third-party components"
        # (StyleGAN2 code under NVIDIA's non-commercial license, DFDNet under
        # CC BY-NC-SA); nothing published says which terms cover the weights.
        "license": {
            "name": "Apache License 2.0 with non-commercial third-party components",
            "url": "https://github.com/TencentARC/GFPGAN/blob/master/LICENSE", "commercial": "unknown",
            "condition": "the license excepts third-party components that are non-commercial",
        },
        "url": "https://github.com/TencentARC/GFPGAN/releases/download/v1.3.0/GFPGANv1.4.pth",
    },
    {
        "file": "detection_Resnet50_Final.pth",
        "license": _MIT_FACEXLIB,
        "size_mb": 104,
        "size_bytes": 109497761,
        "url": "https://github.com/xinntao/facexlib/releases/download/v0.1.0/detection_Resnet50_Final.pth",
    },
    {
        "file": "parsing_parsenet.pth",
        "license": _MIT_FACEXLIB,
        "size_mb": 81,
        "size_bytes": 85331193,
        "url": "https://github.com/xinntao/facexlib/releases/download/v0.2.2/parsing_parsenet.pth",
    },
]
