"""The image-editing packs a person installs from Manage Image Models.

One table declares which registry entries make a chat photo tool work, and
every refusal message, the /imagemodel listing and the modal's "Image editing"
section read it. A tool that is missing its pack names this modal, not the
Video one, and never downloads on its own.
"""

from __future__ import annotations

import os
import time
from typing import Dict, Iterable, List, Optional

INSTALL_HINT = "Open Manage Image Models, Image editing, and install it."
INSTALL_HINT_3D = "Open Manage Image Models, 3D models, and install it."

# id doubles as the registry entry the Install button starts; `requires` on that
# entry pulls the companions (Qwen's encoder and VAE, PuLID's face files).
PACKS = (
    {
        "id": "qwen-image-edit",
        "name": "Qwen-Image-Edit 2509 (FP8)",
        "short": "Qwen-Image-Edit",
        "description": "Instruction edits, inpaint and outpaint in chat, with up to three "
                       "reference images. Chat prefers this pack when it is installed. "
                       "Apache-2.0.",
        "tools": ("edit_image", "inpaint_image", "outpaint_image"),
    },
    {
        "id": "flux-kontext-dev",
        "name": "FLUX.1 Kontext [dev]",
        "short": "FLUX.1 Kontext",
        "description": "Instruction edits; the fallback when Qwen-Image-Edit is not "
                       "installed. FLUX.1 non-commercial license.",
        "tools": ("edit_image", "inpaint_image", "outpaint_image"),
    },
    {
        "id": "moss-image-edit",
        "name": "MOSS-Image Edit",
        "short": "MOSS-Image Edit",
        "description": "Instruction edits of one photo with MOSS-Image's edit LoRA: clothing, "
                       "objects and colours, with the rest of the photo kept. Installs MOSS-Image "
                       "when it is not there yet. Apache-2.0.",
        "tools": ("edit_image",),
        # It keeps the photo for a local change and redraws the whole picture
        # for a scene-wide instruction, and nothing tells the two apart before
        # the render, so it runs only when it is chosen by name.
        "auto_pick": False,
    },
    {
        "id": "pulid-flux",
        "name": "PuLID identity on FLUX.1-dev",
        "short": "the PuLID identity pack",
        "description": "A new scene that keeps the face from one photo. Installs PuLID, "
                       "its face analysis files and EVA02-CLIP, and FLUX.1-dev when it "
                       "is not there yet.",
        "tools": ("generate_identity",),
    },
    {
        "id": "bgremove-birefnet",
        "name": "Background removal, BiRefNet general",
        "short": "BiRefNet general",
        "description": "Cuts the subject out with a clean alpha edge. 1024 px matting, a "
                       "few seconds on CPU. MIT.",
        "tools": ("remove_background",),
    },
    {
        "id": "bgremove-u2net",
        "name": "Background removal, u2net",
        "short": "u2net",
        "description": "The small cut-out model: under a second on CPU, softer edges. "
                       "Apache-2.0.",
        "tools": ("remove_background",),
    },
    {
        "id": "zimage-control",
        "name": "Follow a picture (Z-Image ControlNet)",
        "short": "the Z-Image ControlNet pack",
        "description": "On the Image page, Z-Image Turbo pictures follow the pose, depth or outline "
                       "of a picture you choose. Installs the ControlNet and the small models that "
                       "read a pose and depth. Apache-2.0.",
        "tools": ("follow_picture",),
    },
    # Image-to-3D: listed in the modal's own "3D models" section (group "3d").
    {
        "id": "trellis2-int8",
        "name": "TRELLIS.2 image-to-3D",
        "short": "TRELLIS.2 image-to-3D",
        "description": "One picture in, a textured 3D model (.glb) out, on this GPU in about "
                       "2-2.5 minutes. Works best with one subject on a plain background; faces "
                       "are approximate. TRELLIS.2 and BiRefNet are MIT; the image encoder is "
                       "under the DINOv3 License.",
        "tools": ("generate_3d_model",),
        "group": "3d",
    },
    {
        "id": "figure-skeleton",
        "name": "Moves for 3D figures (SkinTokens)",
        "short": "the skeleton model",
        "description": "Gives a 3D model of a standing person or robot a skeleton and a set of moves: "
                       "walk, run, dance, take cover and more. Under a minute on a graphics card. MIT.",
        "tools": ("add_3d_moves",),
        "group": "3d",
    },
)

TOOL_LABELS = {
    "edit_image": "Image editing",
    "inpaint_image": "Inpainting",
    "outpaint_image": "Outpainting",
    "generate_identity": "Identity generation",
    "remove_background": "Background removal",
    "follow_picture": "Following a picture",
    "generate_3d_model": "Image-to-3D",
    "add_3d_moves": "Adding moves",
}

# What only a page offers, so Manage Image Models does not name it as a chat tool.
PAGE_ONLY = frozenset({"follow_picture", "add_3d_moves"})


def _enabled(pack: dict) -> bool:
    flag = pack.get("flag")
    return not flag or os.environ.get(flag) == "1"


def enabled_packs() -> List[dict]:
    return [p for p in PACKS if _enabled(p)]


def pack_by_id(pack_id: str) -> Optional[dict]:
    for pack in enabled_packs():
        if pack["id"] == pack_id:
            return pack
    return None


def packs_for_tool(tool: str) -> List[dict]:
    return [p for p in PACKS if tool in p["tools"]]


def auto_pick(pack_id: str) -> bool:
    """Whether 'auto' may choose this pack. A pack that declares
    ``auto_pick: False`` runs only when it is named."""
    for pack in PACKS:
        if pack["id"] == pack_id:
            return bool(pack.get("auto_pick", True))
    return True


def _video_api():
    from backend.api import batch_video_generation_api as video_api
    return video_api


def pack_plan(pack: dict) -> List[str]:
    return _video_api()._resolve_download_plan(pack["id"])


def pack_installed(pack: dict) -> bool:
    api = _video_api()
    return all(api._check_model_downloaded(eid) for eid in pack_plan(pack))


def commercial_block_reason(pack_id: str) -> Optional[str]:
    """Why Commercial-safe models refuses a pack (any file of its install plan), or None."""
    from backend.services import video_model_registry as vmr
    return vmr.commercial_block_reason(pack_id)


def _plan_notices(plan: List[str]) -> List[Dict]:
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, license_notice

    notices = []
    for eid in plan:
        entry = VIDEO_MODEL_REGISTRY.get(eid) or {}
        lic = license_notice(entry)
        if lic and not any(n["name"] == lic.get("name") for n in notices):
            notices.append({
                "model": entry.get("name") or eid,
                "name": lic.get("name"),
                "attribution": lic.get("attribution"),
                "condition": lic.get("condition") or lic.get("note"),
                "url": lic.get("url"),
            })
    return notices


def pack_rows() -> List[Dict]:
    """Rows for the modal's Image editing section, in table order."""
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, license_fields

    api = _video_api()
    rows = []
    for pack in enabled_packs():
        plan = pack_plan(pack)
        present = {eid: api._check_model_downloaded(eid) for eid in plan}
        installed = all(present.values())
        size = round(sum(float(VIDEO_MODEL_REGISTRY[eid].get("size_gb") or 0) for eid in plan), 2)
        # What Install would fetch now: companions already on disk (flux-dev
        # under PuLID, say) are not counted twice.
        download = round(sum(
            float(VIDEO_MODEL_REGISTRY[eid].get("size_gb") or 0)
            for eid in plan if not present[eid]
        ), 2)
        rows.append({
            "id": pack["id"],
            "path": f"comfy:{pack['id']}",
            "name": pack["name"],
            "description": pack["description"],
            "size_gb": size,
            "download_gb": download,
            "installed": installed,
            "is_downloaded": installed,
            "missing_files": [] if installed else api._missing_check_files(pack["id"]),
            "incomplete_files": {} if installed else api._incomplete_check_files(pack["id"]),
            "tools": list(pack["tools"]),
            "chat_tools": [t for t in pack["tools"] if t not in PAGE_ONLY],
            "entries": plan,
            "group": pack.get("group", "editing"),
            # Licenses in the plan that ask for a credit (DINOv3 under
            # TRELLIS.2), shown in full beside the Install button.
            "notices": _plan_notices(plan),
            **license_fields(pack["id"]),
        })
    return rows


def tool_ready(tool: str) -> bool:
    return any(pack_installed(p) for p in packs_for_tool(tool))


def missing_message(tool: str, installed: Iterable[str] = ()) -> str:
    """One sentence shape for every photo tool that lacks its pack.

    ``installed`` is the ids of packs that are present. One of them that only
    runs by name is left out of what to install and named as a choice instead,
    which is what 'auto' says when it is the only pack on the machine.
    """
    label = TOOL_LABELS.get(tool, tool)
    packs = packs_for_tool(tool)
    if not packs:
        return f"{label} is not available on this install."
    present = set(installed)
    by_name = [p for p in packs if p["id"] in present and not auto_pick(p["id"])]
    wanted = [p for p in packs if p not in by_name] or packs
    names = " or ".join(p["short"] for p in wanted)
    hint = INSTALL_HINT_3D if all(p.get("group") == "3d" for p in wanted) else INSTALL_HINT
    message = f"{label} needs {names}, which is not installed. {hint}"
    for pack in by_name:
        message += (f" {pack['short']} is installed and runs when it is chosen by name"
                    f" ('{pack['id']}').")
    return message


def require_pack_network(pack_id: str) -> None:
    """Raise NetworkAccessBlocked unless Network Access allows what installing the pack fetches."""
    from backend.services.video_model_registry import VIDEO_MODEL_REGISTRY, require_entry_network
    for model_id in pack_plan(pack_by_id(pack_id)):
        if not _video_api()._check_model_downloaded(model_id):
            require_entry_network(VIDEO_MODEL_REGISTRY[model_id])


class PackInstallFailed(RuntimeError):
    """A pack a job needed could not be downloaded; the message says why."""


def install_pack(pack_id: str, *, should_stop=None, on_progress=None, poll_s: float = 1.0) -> None:
    """Download a pack and return once it is installed, for work that needs it
    first. The machine brings down one model at a time, so this waits for its
    turn. ``on_progress(percent)`` hears how far it is, None before its turn.
    Raises PackInstallFailed, or RenderStopped when ``should_stop()`` says so
    (a download under way then finishes by itself)."""
    from backend.api import batch_image_generation_api as image_api
    from backend.services.gpu_resource_policy import RenderStopped
    pack = pack_by_id(pack_id)
    if pack is None:
        raise PackInstallFailed(f"Unknown pack: {pack_id}")
    plan = set(pack_plan(pack))
    begun = False
    while not pack_installed(pack):
        if should_stop is not None and should_stop():
            raise RenderStopped(f"stopped while {pack['short']} was being installed")
        status = _video_api().get_video_model_download_state()
        if status.get("is_downloading"):
            ours = status.get("current_model") in plan
            begun = begun or ours
            if on_progress is not None:
                on_progress(float(status.get("progress") or 0) if ours else None)
        elif begun:
            raise PackInstallFailed(str(status.get("error") or f"{pack['short']} did not finish downloading."))
        else:
            answer = image_api._start_image_model_download(pack_id)
            response, code = answer if isinstance(answer, tuple) else (answer, answer.status_code)
            if code < 400:
                begun = True
            # 409: another download began in between, and this one waits for it.
            elif code != 409 or not _video_api().get_video_model_download_state().get("is_downloading"):
                error = (response.get_json(silent=True) or {}).get("error")
                raise PackInstallFailed(str((error.get("message") if isinstance(error, dict) else error) or f"{pack['short']} could not be downloaded."))
        time.sleep(poll_s)
