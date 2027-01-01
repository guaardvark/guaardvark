"""Core image upscaling logic.

Handles pre/post-processing, tiling, and single-image inference.
Works with any spandrel-loaded model.
"""
import logging
import math
import threading
from pathlib import Path
from typing import Optional, Tuple

import cv2
import numpy as np
import torch

from service.model_manager import (
    FACE_ENHANCE_DIR,
    GFPGAN_FILE,
    face_helper_dir,
    missing_face_enhance_message,
)

logger = logging.getLogger("upscaling.upscaler")

_face_restorer = None
_gfpgan_import_error: Optional[str] = None
_face_helper_swap_lock = threading.Lock()


class FaceEnhanceUnavailable(RuntimeError):
    """Face Enhancement was asked for and cannot run. The message says why
    and, when an Install fixes it, names the Install."""


_gfpgan_was_absent = False


def _gfpgan_on_disk() -> bool:
    import importlib
    import importlib.util
    importlib.invalidate_caches()
    try:
        return importlib.util.find_spec("gfpgan") is not None
    except (ImportError, ValueError):
        return False


def _gfpganer_class():
    """GFPGANer, or None when gfpgan does not import in this service. A failed
    import is tried once, except that a package that was absent is tried again
    once it is on disk (installed while the service runs)."""
    global _gfpgan_import_error, _gfpgan_was_absent
    if _gfpgan_import_error is not None and not (_gfpgan_was_absent and _gfpgan_on_disk()):
        return None
    try:
        # basicsr 1.4.2 still imports torchvision.transforms.functional_tensor, which
        # torchvision 0.17+ removed. Alias it back to functional so the old API resolves.
        import sys
        from torchvision.transforms import functional as tv_functional
        sys.modules.setdefault("torchvision.transforms.functional_tensor", tv_functional)
        from gfpgan import GFPGANer
    except Exception as e:  # noqa: BLE001 - a broken CV stack fails in many ways
        _gfpgan_was_absent = isinstance(e, ModuleNotFoundError) and not _gfpgan_on_disk()
        _gfpgan_import_error = str(e) or type(e).__name__
        logger.warning(f"Face Enhancement is unavailable: gfpgan does not import ({e})")
        return None
    _gfpgan_import_error = None
    _gfpgan_was_absent = False
    return GFPGANer


def face_enhance_supported() -> bool:
    """Whether Face Enhancement can run here once its weights are installed."""
    return _gfpganer_class() is not None


def face_enhance_unavailable_message() -> Optional[str]:
    """Why a Face Enhancement request cannot run, or None when it can."""
    if not face_enhance_supported():
        return (
            "Face Enhancement cannot run on this install: the gfpgan package does "
            f"not load in the upscaling service ({_gfpgan_import_error}). Turning Face "
            "Enhancement on in the Upscaling page installs it (or POST "
            "/api/upscaling/face-enhance/packages/install); turn it off to upscale without it."
        )
    return missing_face_enhance_message()


def _helper_for_large_pictures(helper_cls):
    """``helper_cls`` (facexlib's FaceRestoreHelper) for pictures over
    GPU_OUTPUT_PIXELS too. It looks for faces in the whole picture on the GPU,
    where a 192 megapixel one ran out of memory, and lays each face back with
    the whole picture in 64-bit floats. Here faces are looked for in a smaller
    copy and laid back in their own surroundings."""

    class LargePictures(helper_cls):
        def get_face_landmarks_5(self, *args, **kwargs):
            height, width = self.input_img.shape[:2]
            if height * width > GPU_OUTPUT_PIXELS:
                kwargs["resize"] = int(min(height, width) * math.sqrt(FACE_SEARCH_PIXELS / (height * width)))
            return super().get_face_landmarks_5(*args, **kwargs)

        def paste_faces_to_input_image(self, save_path=None, upsample_img=None):
            picture = self.input_img
            height, width = picture.shape[:2]
            if height * width <= GPU_OUTPUT_PIXELS:
                return super().paste_faces_to_input_image(save_path, upsample_img)
            picture = picture.copy()
            faces, places = self.restored_faces, self.inverse_affine_matrices
            try:
                for face, place in zip(faces, places):
                    side_y, side_x = face.shape[:2]
                    corners = np.array([[0, 0, 1], [side_x, 0, 1], [0, side_y, 1], [side_x, side_y, 1]]) @ place.T
                    left, top = np.clip(np.floor(corners.min(0)).astype(int) - 2, 0, [width, height])
                    right, bottom = np.clip(np.ceil(corners.max(0)).astype(int) + 2, 0, [width, height])
                    if right <= left or bottom <= top:
                        continue
                    moved = place.copy()
                    moved[:, 2] -= [left, top]
                    self.input_img = picture[top:bottom, left:right]
                    self.restored_faces, self.inverse_affine_matrices = [face], [moved]
                    picture[top:bottom, left:right] = super().paste_faces_to_input_image()
            finally:
                self.restored_faces, self.inverse_affine_matrices = faces, places
            return picture

    return LargePictures


def _gfpganer_reading_helper_from(helper_dir: Path, **kwargs):
    """GFPGANer whose face detector and parser load from ``helper_dir``.

    GFPGANer hands FaceRestoreHelper a fixed model_rootpath ('gfpgan/weights',
    relative to the working directory) and takes no argument to change it, so
    the helper class it builds is swapped for the length of the constructor.
    facexlib downloads a file it does not find in that folder; the caller has
    checked that both are in helper_dir. Same approach as the backend's
    face_restoration_service (sidecars do not import the backend).
    """
    import gfpgan.utils as gfpgan_utils

    with _face_helper_swap_lock:
        helper_cls = gfpgan_utils.FaceRestoreHelper

        def helper(*args, **helper_kwargs):
            helper_kwargs["model_rootpath"] = str(helper_dir)
            return _helper_for_large_pictures(helper_cls)(*args, **helper_kwargs)

        gfpgan_utils.FaceRestoreHelper = helper
        try:
            return gfpgan_utils.GFPGANer(**kwargs)
        finally:
            gfpgan_utils.FaceRestoreHelper = helper_cls


def _get_face_restorer():
    """The GFPGAN face restorer, built from the installed files only.

    Raises FaceEnhanceUnavailable when gfpgan does not import or a weight file
    is missing: weights arrive through the Install, never from here.
    """
    global _face_restorer
    if _face_restorer is None:
        problem = face_enhance_unavailable_message()
        if problem:
            raise FaceEnhanceUnavailable(problem)
        _face_restorer = _gfpganer_reading_helper_from(
            face_helper_dir(),
            model_path=str(FACE_ENHANCE_DIR / GFPGAN_FILE),
            upscale=1,
            arch='clean',
            channel_multiplier=2,
            bg_upsampler=None,
        )
    return _face_restorer


def _pre_process(
    img: np.ndarray,
    device: str = "cuda",
    precision: str = "bf16",
) -> torch.Tensor:
    """Convert HWC uint8 numpy image to NCHW float tensor on device."""
    # Copy so frames from ffmpeg/cv2 (often non-writable) are safe for torch.
    arr = np.array(img, copy=True, dtype=np.uint8)
    tensor = torch.from_numpy(arr.transpose(2, 0, 1)).float() / 255.0
    tensor = tensor.unsqueeze(0).to(device)
    if precision == "bf16" and torch.cuda.is_available() and torch.cuda.is_bf16_supported():
        tensor = tensor.bfloat16()
    elif precision == "fp16":
        tensor = tensor.half()
    return tensor


class UnusableOutputError(ValueError):
    """The model returned something that is not a picture. The message says what."""


# An input whose brightest value is at or below this is treated as black, so a
# black result from it is not a fault.
_BLACK_INPUT_MAX = 16


def _require_finite(output: torch.Tensor) -> None:
    """Raise UnusableOutputError when the model's output holds NaN or infinity."""
    if not torch.isfinite(output).all():
        raise UnusableOutputError(
            "The upscaling model returned no picture (its output is not a number). "
            "Nothing was saved. Pick another model."
        )


def _require_not_black(brightest: float, img: np.ndarray) -> None:
    """Raise UnusableOutputError when the output, whose highest value is
    ``brightest``, is black all over although the input was not."""
    if brightest * 255.0 < 0.5 and int(img.max()) > _BLACK_INPUT_MAX:
        raise UnusableOutputError(
            "The upscaling model returned an all-black picture from an input that "
            "is not black. Nothing was saved. Pick another model."
        )


def _require_picture(output: torch.Tensor, img: np.ndarray) -> None:
    """Raise UnusableOutputError when the model's output is not a picture."""
    _require_finite(output)
    _require_not_black(float(output.max()), img)


def _post_process(tensor: torch.Tensor) -> np.ndarray:
    """Convert NCHW float tensor to HWC uint8 numpy image."""
    output = tensor.squeeze(0).float().clamp(0, 1).cpu().numpy()
    output = (output.transpose(1, 2, 0) * 255.0).round().astype(np.uint8)
    return output


# A result of more pixels than this is put together in main memory, tile by
# tile. Measured on a 12 megapixel photo at 4x (4x_foolhardy_Remacri, fp16,
# 2027-01-01): 10.3 GiB reserved on the GPU when it was held there whole, 3.7
# this way, the same pixels. An 8K video frame (33 million) stays on the GPU.
GPU_OUTPUT_PIXELS = 40_000_000
# The size a larger result is brought to for finding its faces, which takes
# about 200 bytes a pixel on the GPU: 3.2 GiB at 12.6 million pixels, 9.0 at 40
# million (the same day and card, 16 GB).
FACE_SEARCH_PIXELS = 12_000_000


def _tiles(
    img_tensor: torch.Tensor,
    model: torch.nn.Module,
    scale: int,
    tile_size: int,
    device: str,
    tile_pad: int = 10,
):
    """Run ``model`` over the picture in tiles, to avoid VRAM OOM; yields each
    tile's output with the rows and columns of the result it belongs to."""
    _batch, _channel, height, width = img_tensor.shape

    tiles_x = math.ceil(width / tile_size)
    tiles_y = math.ceil(height / tile_size)

    for y in range(tiles_y):
        for x in range(tiles_x):
            x_start = x * tile_size
            x_end = min(x_start + tile_size, width)
            y_start = y * tile_size
            y_end = min(y_start + tile_size, height)

            x_start_pad = max(x_start - tile_pad, 0)
            x_end_pad = min(x_end + tile_pad, width)
            y_start_pad = max(y_start - tile_pad, 0)
            y_end_pad = min(y_end + tile_pad, height)

            tile = img_tensor[:, :, y_start_pad:y_end_pad, x_start_pad:x_end_pad].to(device)

            with torch.no_grad():
                out_tile = model(tile)

            ox_start = x_start * scale
            ox_end = x_end * scale
            oy_start = y_start * scale
            oy_end = y_end * scale

            crop_x_start = (x_start - x_start_pad) * scale
            crop_x_end = crop_x_start + (x_end - x_start) * scale
            crop_y_start = (y_start - y_start_pad) * scale
            crop_y_end = crop_y_start + (y_end - y_start) * scale

            yield (slice(oy_start, oy_end), slice(ox_start, ox_end),
                   out_tile[:, :, crop_y_start:crop_y_end, crop_x_start:crop_x_end])


def _tile_process(img_tensor: torch.Tensor, model: torch.nn.Module, scale: int, tile_size: int, device: str) -> torch.Tensor:
    """The whole output of ``model`` over the picture, as a tensor: on the GPU, or
    in main memory when it is larger than GPU_OUTPUT_PIXELS."""
    batch, channel, height, width = img_tensor.shape
    out_h, out_w = height * scale, width * scale
    output = torch.zeros((batch, channel, out_h, out_w), dtype=img_tensor.dtype,
                         device="cpu" if out_h * out_w > GPU_OUTPUT_PIXELS else device)
    for rows, columns, tile in _tiles(img_tensor, model, scale, tile_size, device):
        output[:, :, rows, columns] = tile
    return output


def _tile_to_picture(img_tensor: torch.Tensor, model: torch.nn.Module, scale: int, tile_size: int, device: str,
                     img: np.ndarray) -> np.ndarray:
    """_tile_process, _require_picture and _post_process a tile at a time, for a
    result too large to hold as a tensor. The same pixels come out."""
    _batch, channel, height, width = img_tensor.shape
    picture = np.empty((height * scale, width * scale, channel), dtype=np.uint8)
    brightest = 0.0
    for rows, columns, tile in _tiles(img_tensor, model, scale, tile_size, device):
        _require_finite(tile)
        brightest = max(brightest, float(tile.max()))
        picture[rows, columns] = _post_process(tile)
    _require_not_black(brightest, img)
    return picture


def fit_long_edge(width: int, height: int, long_edge: int) -> Tuple[int, int]:
    """(width, height) scaled so the longer side is ``long_edge``, aspect kept.

    A 4K target is 3840 on the long side: 1920x1080 -> 3840x2160 and a
    portrait 1080x1920 -> 2160x3840.
    """
    factor = long_edge / max(width, height)
    return max(1, round(width * factor)), max(1, round(height * factor))


def _sharpen(img: np.ndarray, amount: float = 0.3, radius: int = 1) -> np.ndarray:
    """Apply a mild unsharp mask to restore micro-contrast after upscaling.

    Args:
        img: HWC uint8 BGR image.
        amount: Sharpening strength (0.0 = none, 1.0 = full).
        radius: Gaussian blur kernel radius (1 = 3x3, 2 = 5x5).
    """
    ksize = radius * 2 + 1
    blurred = cv2.GaussianBlur(img, (ksize, ksize), 0)
    # Into the blurred copy, so a large picture is held twice and not three times.
    return cv2.addWeighted(img, 1.0 + amount, blurred, -amount, 0, dst=blurred)


@torch.no_grad()
def upscale_image(
    img: np.ndarray,
    model: torch.nn.Module,
    scale: int,
    outscale: Optional[float] = None,
    tile_size: int = 0,
    device: str = "cuda",
    precision: str = "bf16",
    sharpen: float = 0.3,
    denoise_strength: float = 0.0,
    two_pass: bool = False,
    face_enhance: bool = False,
    target_size: Optional[Tuple[int, int]] = None,
) -> np.ndarray:
    """Upscale a single image (HWC uint8 numpy).

    Args:
        img: Input image as HWC uint8 numpy array (BGR).
        model: Loaded spandrel model.
        scale: Model's native scale factor.
        outscale: Desired output scale. If different from model scale,
                  LANCZOS4 post-resize is applied.
        tile_size: Tile size for processing. 0 = no tiling.
        device: torch device string.
        precision: "bf16", "fp16", or "fp32".
        sharpen: Post-upscale unsharp mask strength (0.0 to disable).
        target_size: Exact output (width, height). The model runs at its
                  native scale and LANCZOS4 resizes to this; overrides outscale.

    Returns:
        Upscaled image as HWC uint8 numpy array (BGR).
    """
    h_in, w_in = img.shape[:2]

    # Strip alpha channel entirely if present (prevents transparent black frames)
    if len(img.shape) == 3 and img.shape[2] == 4:
        img = img[:, :, :3]

    if denoise_strength > 0:
        strength = int(denoise_strength * 10)
        if strength > 0:
            img = cv2.fastNlMeansDenoisingColored(img, None, h=strength, hColor=strength, templateWindowSize=7, searchWindowSize=21)

    tensor = _pre_process(img, device=device, precision=precision)

    passes = 2 if two_pass else 1
    output = None
    for n in range(1, passes + 1):
        if n > 1:
            tensor = tensor.clamp(0, 1)
        last = n == passes
        if tile_size > 0 and last and tensor.shape[2] * tensor.shape[3] * scale ** 2 > GPU_OUTPUT_PIXELS:
            output = _tile_to_picture(tensor, model, scale, tile_size, device, img)
        elif tile_size > 0:
            tensor = _tile_process(tensor, model, scale, tile_size, device)
        else:
            tensor = model(tensor)
    scale = scale ** passes

    if output is None:
        _require_picture(tensor, img)
        output = _post_process(tensor)
    del tensor

    if target_size is not None:
        target_w, target_h = int(target_size[0]), int(target_size[1])
        if output.shape[1] != target_w or output.shape[0] != target_h:
            output = cv2.resize(output, (target_w, target_h), interpolation=cv2.INTER_LANCZOS4)
    elif outscale is not None and abs(outscale - scale) > 0.01:
        target_w = int(w_in * outscale)
        target_h = int(h_in * outscale)
        output = cv2.resize(output, (target_w, target_h), interpolation=cv2.INTER_LANCZOS4)

    if face_enhance:
        restorer = _get_face_restorer()
        _, _, restored_img = restorer.enhance(output, has_aligned=False, only_center_face=False, paste_back=True)
        if restored_img is not None:
            output = restored_img

    if sharpen > 0:
        output = _sharpen(output, amount=sharpen)

    return output
